#!/usr/bin/env python3
"""Worker Session Hygiene, SQLite Ledger & 7-Day Backup Engine (#334).

Strict leaf module (imports ONLY Python stdlib + ``platform_io``).
Provides opt-in, transparent lifecycle management for AO-created external CLI
worker sessions without ever silently touching user interactive chats:

- SQLite metadata/ledger store (``STATE_DIR/sessions.db``, WAL, 0600)
- Size-capped gzipped backups (``STATE_DIR/session-backups/<key>.json.gz``)
  with 7-day default retention (configurable 1..90d) and per-item pin/unpin
- 5 hard mechanical veto gates before any auto-cleanup:
  1. AO-origin only (never user-passed ``--session-id``)
  2. Terminal ``completed`` without ``dirty_tree`` or guard violation
  3. Not ``needs_input`` pending resume
  4. Not actively leased/pinned in ``warm_sessions``
  5. No user interactive takeover detected (mtime/size drift > 2s after exit)
- Cooling grace window (default 10 min) or immediate cleanup, strictly via
  official vendor CLI delete/export/import commands (never ``rm -rf`` on vendor
  stores; dead empty Grok worktree parent dirs removed only when cwd is gone
  and 0 session subdirs remain)
- Non-black-box receipt tags and localized EN/ZH user notices
"""

from __future__ import annotations

import contextlib
import gzip
import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import urllib.parse
import uuid
from typing import Any

import platform_io

SCHEMA_VERSION = 1
MAX_BACKUP_TEXT_CHARS = 120_000
MAX_BACKUP_TRACE_CHARS = 60_000
TAKEOVER_MTIME_DRIFT_SEC = 2.0
VENDOR_CLI_TIMEOUT_SEC = 8

DEFAULT_SESSION_HYGIENE_CONFIG: dict[str, Any] = {
    "auto_cleanup": False,
    "cleanup_timing": "after_idle",  # "after_idle" (recommended) | "immediate"
    "idle_grace_minutes": 10,
    "backup_before_delete": True,
    "backup_retention_days": 7,
    "keep_on_error": True,
    "keep_on_needs_input": True,
    "keep_on_user_takeover": True,
}

VALID_CLEANUP_TIMINGS = frozenset({"after_idle", "immediate"})

SESSION_HYGIENE_CAPABILITIES: dict[str, dict[str, Any]] = {
    "pi": {
        "tier": "isolated",
        "supports_auto_delete": True,
        "supports_lossless_restore": True,
        "supports_preallocate": True,
        "delete_method": "ao_private_jsonl",
        "note_en": "Zero external sidebar pollution (uses --no-session or AO private --session-dir; 100% restorable).",
        "note_zh": "零外部侧边栏污染（使用 --no-session 或 AO 私有 --session-dir；支持 100% 无损还原）。",
    },
    "api": {
        "tier": "zero",
        "supports_auto_delete": False,
        "supports_lossless_restore": False,
        "supports_preallocate": False,
        "delete_method": "none",
        "note_en": "Stateless HTTP API; creates zero local CLI sidebar sessions.",
        "note_zh": "无状态 HTTP API，不产生任何本地 CLI 侧边栏会话。",
    },
    "acp": {
        "tier": "zero",
        "supports_auto_delete": False,
        "supports_lossless_restore": False,
        "supports_preallocate": False,
        "delete_method": "none",
        "note_en": "ACP stdio transport; persistence depends on the target ACP agent.",
        "note_zh": "ACP stdio 传输通道；是否落盘取决于目标 ACP 代理。",
    },
    "grok": {
        "tier": "managed_cli",
        "supports_auto_delete": True,
        "supports_lossless_restore": False,
        "supports_preallocate": True,
        "delete_method": "grok sessions delete <id>",
        "note_en": "Pre-allocates -s <uuid> and cleans via `grok sessions delete`; backup is readable with 1-click context carry-over (Grok CLI has no import command).",
        "note_zh": "启动前预分配 -s <uuid>，通过官方 `grok sessions delete` 清理；备份支持网页完整回看与一键带上下文续聊（Grok CLI 暂无导入命令）。",
    },
    "opencode": {
        "tier": "managed_cli",
        "supports_auto_delete": True,
        "supports_lossless_restore": True,
        "supports_preallocate": False,
        "delete_method": "opencode session export + delete",
        "note_en": "Runs with --archived; exports JSON before `opencode session delete` and supports lossless `opencode session import` restore.",
        "note_zh": "默认带 --archived 运行；清理前自动 `session export` 备份，支持 7 天内无损 `session import` 还原回 OpenCode。",
    },
    "gemini": {
        "tier": "managed_cli",
        "supports_auto_delete": True,
        "supports_lossless_restore": False,
        "supports_preallocate": False,
        "delete_method": "gemini --delete-session <id>",
        "note_en": "Cleans via official `gemini --delete-session <id>`; backup is readable with context carry-over.",
        "note_zh": "通过官方 `gemini --delete-session <id>` 清理；备份支持网页回看与带上下文续聊。",
    },
    "codex": {
        "tier": "residue_only",
        "supports_auto_delete": False,
        "supports_lossless_restore": False,
        "supports_preallocate": False,
        "delete_method": "unsupported",
        "note_en": "Tracked in AO ledger with readable backup; auto-delete unsupported (Codex `--ephemeral --json` has upstream hang bug #16781 and no non-interactive session delete).",
        "note_zh": "已在 AO 台账记录并可回看；暂不支持自动清理（Codex `--ephemeral --json` 存在上游挂死缺陷 #16781 且无官方静默删会话命令）。",
    },
    "claude": {
        "tier": "residue_only",
        "supports_auto_delete": False,
        "supports_lossless_restore": False,
        "supports_preallocate": False,
        "delete_method": "unsupported",
        "note_en": "Tracked in AO ledger with readable backup; auto-delete unsupported (Claude CLI has no official session delete command and `--no-session-persistence` leaks ai-title stubs #49565).",
        "note_zh": "已在 AO 台账记录并可回看；暂不支持自动清理（Claude CLI 无官方删除命令，且 `--no-session-persistence` 存在残片泄漏 #49565）。",
    },
    "kimi": {
        "tier": "residue_only",
        "supports_auto_delete": False,
        "supports_lossless_restore": False,
        "supports_preallocate": False,
        "delete_method": "unsupported",
        "note_en": "Tracked in AO ledger with readable backup; auto-delete unsupported (Kimi CLI exposes `session list` only, no delete command).",
        "note_zh": "已在 AO 台账记录并可回看；暂不支持自动清理（Kimi CLI 仅提供 `session list`，暂无官方删除命令）。",
    },
}

_SAFE_KEY_RE = re.compile(r"[^a-zA-Z0-9._-]")
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def default_state_root() -> pathlib.Path:
    override = os.environ.get("AGENT_OFFLOAD_STATE_ROOT", "").strip()
    if override:
        return pathlib.Path(override).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    if xdg:
        return pathlib.Path(xdg).expanduser() / "agent-offload"
    try:
        home = pathlib.Path.home()
        if str(home) and home.exists():
            return home / ".local" / "state" / "agent-offload"
    except Exception:
        pass
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    return pathlib.Path(tempfile.gettempdir()) / f"agent-offload-{uid}"


def db_path(state_root: pathlib.Path | None = None) -> pathlib.Path:
    root = state_root if state_root is not None else default_state_root()
    return root / "sessions.db"


def backups_dir(state_root: pathlib.Path | None = None) -> pathlib.Path:
    root = state_root if state_root is not None else default_state_root()
    return root / "session-backups"


def _ensure_private_dir(path: pathlib.Path) -> pathlib.Path:
    path.mkdir(parents=True, exist_ok=True)
    if not platform_io.is_windows():
        with contextlib.suppress(OSError):
            os.chmod(path, 0o700)
    return path


def _chmod_private_file(path: pathlib.Path) -> None:
    if not platform_io.is_windows():
        with contextlib.suppress(OSError):
            os.chmod(path, 0o600)


def make_session_key(backend: str, session_id: str) -> str:
    b = (backend or "").strip().lower()
    sid = (session_id or "").strip()
    return f"{b}:{sid}"


def _safe_filename(session_key: str) -> str:
    cleaned = _SAFE_KEY_RE.sub("_", session_key)
    if len(cleaned) > 96:
        digest = uuid.uuid5(uuid.NAMESPACE_URL, session_key).hex[:12]
        cleaned = f"{cleaned[:80]}_{digest}"
    return cleaned


def get_backend_capability(backend: str) -> dict[str, Any]:
    b = (backend or "").strip().lower()
    cap = SESSION_HYGIENE_CAPABILITIES.get(b)
    if cap is not None:
        return dict(cap)
    return {
        "tier": "residue_only",
        "supports_auto_delete": False,
        "supports_lossless_restore": False,
        "supports_preallocate": False,
        "delete_method": "unsupported",
        "note_en": "Custom/plugin backend; session persistence depends on the connector.",
        "note_zh": "自定义或插件连接器；会话落盘与清理取决于具体插件实现。",
    }


def get_hygiene_config(user_config: dict[str, Any] | None = None) -> dict[str, Any]:
    raw = (
        user_config.get("session_hygiene")
        if isinstance(user_config, dict) and isinstance(user_config.get("session_hygiene"), dict)
        else {}
    )
    out = dict(DEFAULT_SESSION_HYGIENE_CONFIG)
    if "auto_cleanup" in raw:
        out["auto_cleanup"] = bool(raw["auto_cleanup"])
    timing = str(raw.get("cleanup_timing") or out["cleanup_timing"]).strip().lower()
    out["cleanup_timing"] = timing if timing in VALID_CLEANUP_TIMINGS else "after_idle"
    try:
        grace = int(raw.get("idle_grace_minutes", out["idle_grace_minutes"]))
    except (TypeError, ValueError):
        grace = int(DEFAULT_SESSION_HYGIENE_CONFIG["idle_grace_minutes"])
    out["idle_grace_minutes"] = max(1, min(1440, grace))
    for bkey in ("backup_before_delete", "keep_on_error", "keep_on_needs_input", "keep_on_user_takeover"):
        if bkey in raw:
            out[bkey] = bool(raw[bkey])
    try:
        days = int(raw.get("backup_retention_days", out["backup_retention_days"]))
    except (TypeError, ValueError):
        days = int(DEFAULT_SESSION_HYGIENE_CONFIG["backup_retention_days"])
    out["backup_retention_days"] = max(1, min(90, days))
    return out


def validate_hygiene_patch(patch: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Validate partial config updates from Web UI or CLI. Returns (cleaned, errors)."""
    if not isinstance(patch, dict):
        return {}, ["session_hygiene payload must be an object"]
    cleaned: dict[str, Any] = {}
    errors: list[str] = []
    allowed = set(DEFAULT_SESSION_HYGIENE_CONFIG.keys())
    unknown = sorted(set(patch.keys()) - allowed)
    if unknown:
        errors.append(f"Unknown session_hygiene field(s): {', '.join(unknown)}")
    for bkey in ("auto_cleanup", "backup_before_delete", "keep_on_error", "keep_on_needs_input", "keep_on_user_takeover"):
        if bkey in patch:
            if not isinstance(patch[bkey], bool):
                errors.append(f"{bkey} must be a boolean")
            else:
                cleaned[bkey] = patch[bkey]
    if "cleanup_timing" in patch:
        t = str(patch["cleanup_timing"] or "").strip().lower()
        if t not in VALID_CLEANUP_TIMINGS:
            errors.append(f"cleanup_timing must be one of: {', '.join(sorted(VALID_CLEANUP_TIMINGS))}")
        else:
            cleaned["cleanup_timing"] = t
    if "idle_grace_minutes" in patch:
        try:
            v = int(patch["idle_grace_minutes"])
        except (TypeError, ValueError):
            errors.append("idle_grace_minutes must be an integer (1..1440)")
        else:
            if v < 1 or v > 1440:
                errors.append("idle_grace_minutes must be between 1 and 1440")
            else:
                cleaned["idle_grace_minutes"] = v
    if "backup_retention_days" in patch:
        try:
            v = int(patch["backup_retention_days"])
        except (TypeError, ValueError):
            errors.append("backup_retention_days must be an integer (1..90)")
        else:
            if v < 1 or v > 90:
                errors.append("backup_retention_days must be between 1 and 90")
            else:
                cleaned["backup_retention_days"] = v
    return cleaned, errors


def should_preallocate_session_id(
    backend_name: str,
    *,
    clean_session: str | None,
    warm_reused: bool,
) -> str | None:
    """Mint a deterministic UUID before spawning Grok so even SIGKILL/timeout runs stay tracked."""
    if clean_session or warm_reused:
        return None
    if (backend_name or "").strip().lower() == "grok":
        return str(uuid.uuid4())
    return None


@contextlib.contextmanager
def _connect(state_root: pathlib.Path | None = None):
    root = _ensure_private_dir(state_root if state_root is not None else default_state_root())
    path = db_path(root)
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA synchronous=NORMAL")
        _init_schema(conn)
        _chmod_private_file(path)
        yield conn
        conn.commit()
    except Exception:
        with contextlib.suppress(Exception):
            conn.rollback()
        raise
    finally:
        conn.close()


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS worker_sessions (
            session_key TEXT PRIMARY KEY,
            backend TEXT NOT NULL,
            session_id TEXT NOT NULL,
            origin TEXT NOT NULL DEFAULT 'ao',
            scene TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            cwd TEXT NOT NULL DEFAULT '',
            worktree_path TEXT NOT NULL DEFAULT '',
            run_id TEXT NOT NULL DEFAULT '',
            job_id TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            prompt_preview TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'running',
            hygiene_state TEXT NOT NULL DEFAULT 'active',
            pinned INTEGER NOT NULL DEFAULT 0,
            dirty_tree INTEGER NOT NULL DEFAULT 0,
            guard_violation INTEGER NOT NULL DEFAULT 0,
            preallocated INTEGER NOT NULL DEFAULT 0,
            started_at REAL NOT NULL DEFAULT 0,
            finished_at REAL NOT NULL DEFAULT 0,
            eligible_cleanup_at REAL NOT NULL DEFAULT 0,
            cleaned_at REAL NOT NULL DEFAULT 0,
            backup_path TEXT NOT NULL DEFAULT '',
            backup_size_bytes INTEGER NOT NULL DEFAULT 0,
            backup_expires_at REAL NOT NULL DEFAULT 0,
            backup_restorable INTEGER NOT NULL DEFAULT 0,
            vendor_artifact_path TEXT NOT NULL DEFAULT '',
            exit_mtime REAL NOT NULL DEFAULT 0,
            exit_size INTEGER NOT NULL DEFAULT 0,
            last_error TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_ws_state_due
            ON worker_sessions(hygiene_state, eligible_cleanup_at);
        CREATE INDEX IF NOT EXISTS idx_ws_backup_exp
            ON worker_sessions(backup_expires_at);
        CREATE INDEX IF NOT EXISTS idx_ws_backend_started
            ON worker_sessions(backend, started_at DESC);
        """
    )
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )


def _row_to_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    for bkey in ("pinned", "dirty_tree", "guard_violation", "preallocated", "backup_restorable"):
        d[bkey] = bool(d.get(bkey))
    cap = get_backend_capability(str(d.get("backend") or ""))
    d["hygiene_tier"] = cap["tier"]
    d["supports_auto_delete"] = bool(cap["supports_auto_delete"])
    d["supports_lossless_restore"] = bool(cap["supports_lossless_restore"])
    now = time.time()
    if d.get("hygiene_state") == "cooling" and float(d.get("eligible_cleanup_at") or 0) > 0:
        d["cooling_remaining_sec"] = max(0, int(float(d["eligible_cleanup_at"]) - now))
    else:
        d["cooling_remaining_sec"] = 0
    if float(d.get("backup_expires_at") or 0) > 0 and d.get("backup_path"):
        d["backup_remaining_sec"] = max(0, int(float(d["backup_expires_at"]) - now))
    else:
        d["backup_remaining_sec"] = 0
    return d


def locate_vendor_artifact(
    backend: str,
    session_id: str,
    cwd: str = "",
    *,
    session_dir: pathlib.Path | None = None,
) -> pathlib.Path | None:
    """Locate the backend's local session artifact on disk (read-only) for takeover detection."""
    b = (backend or "").strip().lower()
    sid = (session_id or "").strip()
    if not sid:
        return None
    if b == "grok":
        grok_root = pathlib.Path(os.environ.get("GROK_HOME", str(pathlib.Path.home() / ".grok"))).expanduser() / "sessions"
        if not grok_root.exists():
            return None
        if cwd:
            for cand_cwd in dict.fromkeys([cwd, os.path.realpath(cwd)]):
                enc = urllib.parse.quote(cand_cwd, safe="")
                cand = grok_root / enc / sid / "summary.json"
                if cand.exists():
                    return cand
                cand_dir = grok_root / enc / sid
                if cand_dir.exists():
                    return cand_dir
        # Fallback narrow scan of immediate cwd buckets
        try:
            for bucket in grok_root.iterdir():
                if not bucket.is_dir():
                    continue
                cand = bucket / sid / "summary.json"
                if cand.exists():
                    return cand
                cand_dir = bucket / sid
                if cand_dir.exists():
                    return cand_dir
        except OSError:
            pass
        return None
    if b == "pi":
        sdir = session_dir if session_dir is not None else (default_state_root() / "sessions")
        if sdir.exists():
            try:
                for p in sdir.glob(f"*{sid}*.jsonl"):
                    if p.is_file():
                        return p
            except OSError:
                pass
        return None
    if b == "opencode":
        oc_db = pathlib.Path(os.environ.get("XDG_DATA_HOME", str(pathlib.Path.home() / ".local" / "share"))).expanduser() / "opencode" / "opencode.db"
        if oc_db.is_file():
            return oc_db
        return None
    return None


def _read_opencode_session_updated_sec(db_file: pathlib.Path, session_id: str) -> float:
    """Read-only lookup of OpenCode session time_updated (seconds) for takeover detection."""
    try:
        con = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=2.0)
        try:
            for tbl in ("session_v2", "session"):
                try:
                    row = con.execute(f"SELECT time_updated FROM {tbl} WHERE id=?", (session_id,)).fetchone()
                    if row and row[0]:
                        val = float(row[0])
                        return val / 1000.0 if val > 1e12 else val
                except sqlite3.Error:
                    continue
        finally:
            con.close()
    except Exception:
        pass
    return 0.0


def _stat_artifact(path: pathlib.Path | None, *, backend: str = "", session_id: str = "") -> tuple[float, int]:
    if path is None:
        return 0.0, 0
    if (backend or "").strip().lower() == "opencode" and path.suffix == ".db" and session_id:
        ts = _read_opencode_session_updated_sec(path, session_id)
        return ts, 0
    try:
        st = path.stat()
        return float(st.st_mtime), int(st.st_size)
    except OSError:
        return 0.0, 0


def detect_user_takeover(record: dict[str, Any]) -> bool:
    """Return True if the vendor session artifact changed >2s after AO finished (user resumed it)."""
    exit_mtime = float(record.get("exit_mtime") or 0.0)
    exit_size = int(record.get("exit_size") or 0)
    vpath_raw = str(record.get("vendor_artifact_path") or "").strip()
    if not vpath_raw or exit_mtime <= 0.0:
        return False
    vpath = pathlib.Path(vpath_raw)
    if not vpath.exists():
        return False
    cur_mtime, cur_size = _stat_artifact(
        vpath,
        backend=str(record.get("backend") or ""),
        session_id=str(record.get("session_id") or ""),
    )
    if cur_mtime > exit_mtime + TAKEOVER_MTIME_DRIFT_SEC:
        return True
    if exit_size > 0 and cur_size > exit_size and cur_mtime > exit_mtime + 0.5:
        return True
    return False


def _is_warm_session_active(state_root: pathlib.Path, backend: str, session_id: str) -> bool:
    """Check if ``session_id`` is currently pinned or leased in ``warm_sessions.json`` (fail-closed)."""
    wpath = state_root / "warm_sessions.json"
    if not wpath.exists():
        return False
    try:
        data = json.loads(wpath.read_text(encoding="utf-8"))
    except Exception:
        # Fail-closed: if warm_sessions.json exists but is unreadable/mid-write, do NOT delete!
        return True
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        return False
    now = time.time()
    for rec in entries.values():
        if not isinstance(rec, dict):
            continue
        if str(rec.get("session_id") or "") != session_id:
            continue
        rec_backend = str(rec.get("backend") or "").strip().lower()
        if rec_backend and rec_backend != (backend or "").strip().lower():
            continue
        lease_exp = float(rec.get("lease_expires_at") or 0.0)
        if rec.get("lease_id") and lease_exp > now:
            return True
        updated = float(rec.get("updated_at") or 0.0)
        if now - updated < 270.0:
            return True
    return False


def register_session_start(
    *,
    backend: str,
    session_id: str,
    origin: str = "ao",
    scene: str = "",
    model: str = "",
    cwd: str = "",
    worktree_path: str = "",
    run_id: str = "",
    job_id: str = "",
    prompt_preview: str = "",
    preallocated: bool = False,
    state_root: pathlib.Path | None = None,
) -> str:
    """Record a session BEFORE spawning the worker so crashes/timeouts never lose ownership."""
    sid = (session_id or "").strip()
    b = (backend or "").strip().lower()
    if not sid or not b:
        return ""
    key = make_session_key(b, sid)
    now = time.time()
    title = f"[AO:{scene or 'task'}] {(prompt_preview or '').strip().splitlines()[0][:60]}" if prompt_preview else f"[AO:{scene or 'task'}]"
    with _connect(state_root) as conn:
        existing = conn.execute("SELECT origin, pinned FROM worker_sessions WHERE session_key=?", (key,)).fetchone()
        if existing is not None:
            # Never downgrade a user-owned session to ao-owned!
            eff_origin = "user" if existing["origin"] == "user" else (origin or existing["origin"])
            conn.execute(
                """
                UPDATE worker_sessions
                SET origin=?, scene=?, model=?, cwd=?, worktree_path=?, run_id=?, job_id=?,
                    status='running', hygiene_state='active', started_at=?, last_error=''
                WHERE session_key=?
                """,
                (eff_origin, scene, model, cwd, worktree_path, run_id, job_id, now, key),
            )
        else:
            conn.execute(
                """
                INSERT INTO worker_sessions (
                    session_key, backend, session_id, origin, scene, model, cwd, worktree_path,
                    run_id, job_id, title, prompt_preview, status, hygiene_state, preallocated, started_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'running', 'active', ?, ?)
                """,
                (
                    key, b, sid, origin, scene, model, cwd, worktree_path,
                    run_id, job_id, title, (prompt_preview or "")[:400],
                    1 if preallocated else 0, now,
                ),
            )
    return key


def _write_backup_archive(
    *,
    session_key: str,
    record: dict[str, Any],
    prompt_text: str = "",
    output_text: str = "",
    trace_text: str = "",
    changed_files: list[str] | None = None,
    vendor_export_payload: dict[str, Any] | None = None,
    pi_jsonl_content: str | None = None,
    retention_days: int = 7,
    state_root: pathlib.Path | None = None,
) -> tuple[str, int, float, bool]:
    bdir = _ensure_private_dir(backups_dir(state_root))
    bpath = bdir / f"{_safe_filename(session_key)}.json.gz"
    restorable = bool(vendor_export_payload is not None or pi_jsonl_content is not None)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "session_key": session_key,
        "backend": record.get("backend", ""),
        "session_id": record.get("session_id", ""),
        "scene": record.get("scene", ""),
        "model": record.get("model", ""),
        "cwd": record.get("cwd", ""),
        "worktree_path": record.get("worktree_path", ""),
        "title": record.get("title", ""),
        "started_at": record.get("started_at", 0),
        "finished_at": record.get("finished_at", 0),
        "backed_up_at": time.time(),
        "restorable": restorable,
        "prompt": (prompt_text or record.get("prompt_preview") or "")[:MAX_BACKUP_TEXT_CHARS],
        "output": (output_text or "")[:MAX_BACKUP_TEXT_CHARS],
        "trace": (trace_text or "")[:MAX_BACKUP_TRACE_CHARS],
        "changed_files": list(changed_files or [])[:200],
        "vendor_export": vendor_export_payload,
        "pi_jsonl": pi_jsonl_content,
    }
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f"{bpath.name}.", suffix=".tmp", dir=str(bdir))
    try:
        with os.fdopen(fd, "wb") as fh:
            with gzip.GzipFile(filename="", mode="wb", fileobj=fh, mtime=0) as gz:
                gz.write(raw)
        _chmod_private_file(pathlib.Path(tmp_name))
        platform_io.atomic_replace(tmp_name, bpath)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    size_bytes = bpath.stat().st_size if bpath.exists() else 0
    expires_at = time.time() + max(1, int(retention_days)) * 86400
    return str(bpath), int(size_bytes), expires_at, restorable


def _export_vendor_before_delete(
    backend: str,
    session_id: str,
    cwd: str,
    *,
    vendor_artifact_path: str = "",
    state_root: pathlib.Path | None = None,
) -> tuple[dict[str, Any] | None, str | None, str]:
    """Capture official export payload (opencode JSON / pi JSONL / grok Markdown transcript) when supported."""
    b = (backend or "").strip().lower()
    if b == "opencode":
        binary = shutil.which("opencode") or os.path.expanduser("~/.opencode/bin/opencode")
        if binary and os.path.isfile(binary):
            try:
                proc = subprocess.run(
                    [binary, "session", "export", session_id],
                    cwd=cwd if cwd and os.path.isdir(cwd) else None,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=VENDOR_CLI_TIMEOUT_SEC,
                )
                if proc.returncode == 0 and proc.stdout.strip().startswith("{"):
                    parsed = json.loads(proc.stdout)
                    if isinstance(parsed, dict):
                        return parsed, None, ""
            except Exception:
                pass
    elif b == "grok":
        binary = shutil.which("grok") or os.path.expanduser("~/.local/bin/grok")
        if binary and os.path.isfile(binary):
            try:
                proc = subprocess.run(
                    [binary, "export", session_id],
                    cwd=cwd if cwd and os.path.isdir(cwd) else None,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=VENDOR_CLI_TIMEOUT_SEC,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    return None, None, proc.stdout.strip()[:MAX_BACKUP_TEXT_CHARS]
            except Exception:
                pass
    elif b == "pi":
        p = pathlib.Path(vendor_artifact_path) if vendor_artifact_path else None
        if p is None or not p.is_file():
            sdir = (state_root if state_root is not None else default_state_root()) / "sessions"
            p = locate_vendor_artifact("pi", session_id, cwd, session_dir=sdir)
        if p is not None and p.is_file():
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
                if len(text) <= 2_000_000:
                    return None, text, ""
            except OSError:
                pass
    return None, None, ""


def _prune_dead_grok_parent_dir(vendor_artifact_path: str) -> None:
    """Remove an empty Grok encoded-cwd parent dir ONLY if the decoded cwd no longer exists and 0 UUID dirs remain."""
    if not vendor_artifact_path:
        return
    try:
        p = pathlib.Path(vendor_artifact_path)
        parent = p.parent.parent if p.name == "summary.json" else p.parent
        grok_sessions = (
            pathlib.Path(os.environ.get("GROK_HOME", str(pathlib.Path.home() / ".grok"))).expanduser() / "sessions"
        ).resolve()
        if parent.resolve().parent != grok_sessions:
            return
        decoded = urllib.parse.unquote(parent.name)
        if decoded and os.path.exists(decoded):
            return
        # Ensure zero remaining UUID session subdirs inside parent
        for child in parent.iterdir():
            if child.is_dir() and _UUID_RE.match(child.name):
                return
        # Only empty or .cwd file remains for a deleted worktree/temp dir
        shutil.rmtree(parent, ignore_errors=True)
    except Exception:
        pass


def _delete_vendor_session(
    backend: str,
    session_id: str,
    cwd: str,
    *,
    vendor_artifact_path: str = "",
    state_root: pathlib.Path | None = None,
) -> tuple[bool, str]:
    """Delete a session strictly via the vendor's official CLI (or AO's own private pi dir)."""
    b = (backend or "").strip().lower()
    sid = (session_id or "").strip()
    if not sid:
        return False, "empty session_id"

    if b == "grok":
        binary = shutil.which("grok") or os.path.expanduser("~/.local/bin/grok")
        if not binary or not os.path.isfile(binary):
            return False, "grok binary not found"
        try:
            proc = subprocess.run(
                [binary, "sessions", "delete", sid],
                cwd=cwd if cwd and os.path.isdir(cwd) else None,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=VENDOR_CLI_TIMEOUT_SEC,
            )
            if proc.returncode == 0:
                _prune_dead_grok_parent_dir(vendor_artifact_path)
                return True, (proc.stdout or "").strip() or "deleted"
            err = (proc.stderr or proc.stdout or "").strip()
            if "not found" in err.lower() or "no such" in err.lower():
                _prune_dead_grok_parent_dir(vendor_artifact_path)
                return True, "already absent"
            return False, err[:240] or f"exit_code={proc.returncode}"
        except Exception as exc:
            return False, str(exc)[:240]

    if b == "opencode":
        binary = shutil.which("opencode") or os.path.expanduser("~/.opencode/bin/opencode")
        if not binary or not os.path.isfile(binary):
            return False, "opencode binary not found"
        last_err = ""
        for attempt in range(3):
            try:
                proc = subprocess.run(
                    [binary, "session", "delete", sid],
                    cwd=cwd if cwd and os.path.isdir(cwd) else None,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=VENDOR_CLI_TIMEOUT_SEC,
                )
                if proc.returncode == 0:
                    return True, (proc.stdout or "").strip() or "deleted"
                last_err = (proc.stderr or proc.stdout or "").strip()
                if "not found" in last_err.lower():
                    return True, "already absent"
                if "busy" in last_err.lower() or "locked" in last_err.lower():
                    time.sleep(0.25 * (attempt + 1))
                    continue
                return False, last_err[:240] or f"exit_code={proc.returncode}"
            except Exception as exc:
                last_err = str(exc)
                break
        return False, last_err[:240] or "opencode delete failed"

    if b == "gemini":
        binary = shutil.which("gemini")
        if not binary:
            return False, "gemini binary not found"
        try:
            proc = subprocess.run(
                [binary, "--delete-session", sid],
                cwd=cwd if cwd and os.path.isdir(cwd) else None,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=VENDOR_CLI_TIMEOUT_SEC,
            )
            if proc.returncode == 0:
                return True, (proc.stdout or "").strip() or "deleted"
            err = (proc.stderr or proc.stdout or "").strip()
            if "not found" in err.lower():
                return True, "already absent"
            return False, err[:240] or f"exit_code={proc.returncode}"
        except Exception as exc:
            return False, str(exc)[:240]

    if b == "pi":
        # Strictly path-jailed to AO's own private sessions directory!
        sdir = ((state_root if state_root is not None else default_state_root()) / "sessions").resolve()
        target = pathlib.Path(vendor_artifact_path).resolve() if vendor_artifact_path else None
        if target is None or not target.exists():
            located = locate_vendor_artifact("pi", sid, cwd, session_dir=sdir)
            target = located.resolve() if located is not None else None
        if target is None:
            return True, "already absent"
        try:
            target.relative_to(sdir)
        except ValueError:
            return False, "refused: pi session outside AO private session dir"
        try:
            target.unlink(missing_ok=True)
            return True, "deleted from AO private session dir"
        except OSError as exc:
            return False, str(exc)[:240]

    return False, f"backend '{b}' has no official session delete command"


def backup_and_cleanup_session(
    session_key: str,
    *,
    user_config: dict[str, Any] | None = None,
    prompt_text: str = "",
    output_text: str = "",
    trace_text: str = "",
    changed_files: list[str] | None = None,
    force: bool = False,
    state_root: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Backup (if enabled) and remove an AO-owned session from the external CLI store."""
    cfg = get_hygiene_config(user_config)
    root = state_root if state_root is not None else default_state_root()

    with _connect(root) as conn:
        row = conn.execute("SELECT * FROM worker_sessions WHERE session_key=?", (session_key,)).fetchone()
        if row is None:
            return {"ok": False, "session_key": session_key, "error": "session not found"}
        rec = _row_to_dict(row)

    # Hard ownership & liveness vetoes: NEVER delete user-owned or actively running sessions even with force
    if rec.get("origin") == "user":
        return {"ok": False, "session_key": session_key, "skipped": True, "reason": "user_owned"}
    if rec.get("status") == "running":
        return {"ok": False, "session_key": session_key, "skipped": True, "reason": "still_running"}

    if rec.get("pinned") and not force:
        return {"ok": False, "session_key": session_key, "skipped": True, "reason": "pinned"}

    cap = get_backend_capability(rec["backend"])
    if not cap.get("supports_auto_delete"):
        with _connect(root) as conn:
            conn.execute(
                "UPDATE worker_sessions SET hygiene_state='unsupported', notes=? WHERE session_key=?",
                ("backend has no official delete command", session_key),
            )
        return {"ok": False, "session_key": session_key, "skipped": True, "reason": "unsupported_backend"}

    if not force:
        if cfg["keep_on_needs_input"] and rec.get("status") == "needs_input":
            return {"ok": False, "session_key": session_key, "skipped": True, "reason": "needs_input"}
        if cfg["keep_on_error"] and (rec.get("status") != "completed" or rec.get("dirty_tree") or rec.get("guard_violation")):
            return {"ok": False, "session_key": session_key, "skipped": True, "reason": "keep_on_error"}
        if cfg["keep_on_user_takeover"] and detect_user_takeover(rec):
            with _connect(root) as conn:
                conn.execute(
                    "UPDATE worker_sessions SET hygiene_state='takeover', eligible_cleanup_at=0, notes=? WHERE session_key=?",
                    ("user modified session after AO finished; auto-delete cancelled", session_key),
                )
            return {"ok": False, "session_key": session_key, "skipped": True, "reason": "user_takeover"}
        if _is_warm_session_active(root, rec["backend"], rec["session_id"]):
            return {"ok": False, "session_key": session_key, "skipped": True, "reason": "warm_leased"}

    # Step 1: Backup before delete (when enabled or not already backed up)
    bpath = str(rec.get("backup_path") or "")
    bsize = int(rec.get("backup_size_bytes") or 0)
    bexp = float(rec.get("backup_expires_at") or 0.0)
    brestorable = bool(rec.get("backup_restorable"))
    if cfg["backup_before_delete"] and (not bpath or not os.path.exists(bpath)):
        v_export, pi_jsonl, vendor_md = _export_vendor_before_delete(
            rec["backend"],
            rec["session_id"],
            rec.get("cwd", ""),
            vendor_artifact_path=rec.get("vendor_artifact_path", ""),
            state_root=root,
        )
        eff_output = output_text or vendor_md
        bpath, bsize, bexp, brestorable = _write_backup_archive(
            session_key=session_key,
            record=rec,
            prompt_text=prompt_text,
            output_text=eff_output,
            trace_text=trace_text,
            changed_files=changed_files,
            vendor_export_payload=v_export,
            pi_jsonl_content=pi_jsonl,
            retention_days=int(cfg["backup_retention_days"]),
            state_root=root,
        )

    # Step 2: Official vendor CLI delete
    ok, msg = _delete_vendor_session(
        rec["backend"],
        rec["session_id"],
        rec.get("cwd", ""),
        vendor_artifact_path=rec.get("vendor_artifact_path", ""),
        state_root=root,
    )
    now = time.time()
    new_state = ("backed_up" if bpath else "purged") if ok else rec.get("hygiene_state", "kept")
    with _connect(root) as conn:
        conn.execute(
            """
            UPDATE worker_sessions
            SET hygiene_state=?, cleaned_at=?, eligible_cleanup_at=0,
                backup_path=?, backup_size_bytes=?, backup_expires_at=?, backup_restorable=?,
                last_error=?, notes=?
            WHERE session_key=?
            """,
            (
                new_state,
                now if ok else float(rec.get("cleaned_at") or 0.0),
                bpath,
                bsize,
                bexp,
                1 if brestorable else 0,
                "" if ok else msg,
                msg if ok else f"delete failed: {msg}",
                session_key,
            ),
        )
    return {
        "ok": ok,
        "session_key": session_key,
        "backend": rec["backend"],
        "session_id": rec["session_id"],
        "hygiene_state": new_state,
        "backed_up": bool(bpath),
        "backup_retention_days": int(cfg["backup_retention_days"]),
        "restorable": brestorable,
        "message": msg,
    }


def finalize_session_run(
    *,
    backend: str,
    session_id: str | None,
    origin: str = "ao",
    scene: str = "",
    model: str = "",
    cwd: str = "",
    worktree_path: str = "",
    run_id: str = "",
    job_id: str = "",
    status: str = "completed",
    dirty_tree: bool = False,
    guard_violation: bool = False,
    warm_active: bool = False,
    prompt_text: str = "",
    output_text: str = "",
    trace_text: str = "",
    changed_files: list[str] | None = None,
    user_config: dict[str, Any] | None = None,
    state_root: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Finalize a worker run in the ledger, apply the 5 veto gates, and execute/schedule cleanup."""
    root = state_root if state_root is not None else default_state_root()
    cfg = get_hygiene_config(user_config)
    b = (backend or "").strip().lower()
    sid = (session_id or "").strip()

    # Best-effort lazy maintenance of due cooling items & expired 7-day backups
    with contextlib.suppress(Exception):
        reap_due_sessions(user_config=user_config, limit=4, state_root=root)
        expire_old_backups(state_root=root)

    if not sid or b in ("api", "acp"):
        return {
            "tracked": False,
            "action": "none",
            "backend": b,
            "session_id": sid,
            "auto_cleanup": cfg["auto_cleanup"],
        }

    key = make_session_key(b, sid)
    now = time.time()
    sdir = root / "sessions"
    artifact = locate_vendor_artifact(b, sid, cwd, session_dir=sdir)
    exit_mtime, exit_size = _stat_artifact(artifact, backend=b, session_id=sid)
    title = f"[AO:{scene or 'task'}] {(prompt_text or '').strip().splitlines()[0][:60]}" if prompt_text else f"[AO:{scene or 'task'}]"

    # Ensure record exists & update completion metadata
    with _connect(root) as conn:
        existing = conn.execute("SELECT origin, pinned, started_at FROM worker_sessions WHERE session_key=?", (key,)).fetchone()
        eff_origin = "user" if (existing and existing["origin"] == "user") else origin
        is_pinned = bool(existing["pinned"]) if existing else False
        started_at = float(existing["started_at"]) if existing and existing["started_at"] else now
        if existing is None:
            conn.execute(
                """
                INSERT INTO worker_sessions (
                    session_key, backend, session_id, origin, scene, model, cwd, worktree_path,
                    run_id, job_id, title, prompt_preview, status, hygiene_state,
                    dirty_tree, guard_violation, started_at, finished_at,
                    vendor_artifact_path, exit_mtime, exit_size
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'kept', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    key, b, sid, eff_origin, scene, model, cwd, worktree_path,
                    run_id, job_id, title, (prompt_text or "")[:400], status,
                    1 if dirty_tree else 0, 1 if guard_violation else 0,
                    started_at, now, str(artifact) if artifact else "", exit_mtime, exit_size,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE worker_sessions
                SET origin=?, scene=?, model=?, cwd=?, worktree_path=?, run_id=?, job_id=?,
                    title=CASE WHEN title='' THEN ? ELSE title END,
                    prompt_preview=CASE WHEN prompt_preview='' THEN ? ELSE prompt_preview END,
                    status=?, dirty_tree=?, guard_violation=?, finished_at=?,
                    vendor_artifact_path=?, exit_mtime=?, exit_size=?
                WHERE session_key=?
                """,
                (
                    eff_origin, scene, model, cwd, worktree_path, run_id, job_id,
                    title, (prompt_text or "")[:400],
                    status, 1 if dirty_tree else 0, 1 if guard_violation else 0, now,
                    str(artifact) if artifact else "", exit_mtime, exit_size, key,
                ),
            )

    cap = get_backend_capability(b)
    base_disp = {
        "tracked": True,
        "session_key": key,
        "backend": b,
        "session_id": sid,
        "origin": eff_origin,
        "auto_cleanup": cfg["auto_cleanup"],
        "cleanup_timing": cfg["cleanup_timing"],
        "idle_grace_minutes": cfg["idle_grace_minutes"],
        "backup_retention_days": cfg["backup_retention_days"],
        "supports_auto_delete": bool(cap["supports_auto_delete"]),
        "supports_lossless_restore": bool(cap["supports_lossless_restore"]),
    }

    # Always write a lightweight readable backup snapshot when cooling/immediate or backup_before_delete
    # so even before deletion (or if deletion is triggered lazily later), transcript is preserved!
    def _ensure_pre_backup() -> tuple[str, int, float, bool]:
        if not cfg["backup_before_delete"]:
            return "", 0, 0.0, False
        with _connect(root) as conn:
            r = conn.execute("SELECT * FROM worker_sessions WHERE session_key=?", (key,)).fetchone()
            rec_d = _row_to_dict(r) if r else {"backend": b, "session_id": sid}
        v_export, pi_jsonl, vendor_md = _export_vendor_before_delete(
            b, sid, cwd, vendor_artifact_path=str(artifact) if artifact else "", state_root=root
        )
        bp, bs, be, br = _write_backup_archive(
            session_key=key,
            record=rec_d,
            prompt_text=prompt_text,
            output_text=output_text or vendor_md,
            trace_text=trace_text,
            changed_files=changed_files,
            vendor_export_payload=v_export,
            pi_jsonl_content=pi_jsonl,
            retention_days=int(cfg["backup_retention_days"]),
            state_root=root,
        )
        with _connect(root) as conn:
            conn.execute(
                """
                UPDATE worker_sessions
                SET backup_path=?, backup_size_bytes=?, backup_expires_at=?, backup_restorable=?
                WHERE session_key=?
                """,
                (bp, bs, be, 1 if br else 0, key),
            )
        return bp, bs, be, br

    # Veto 1: User-owned or pinned
    if eff_origin == "user" or is_pinned:
        reason = "user_owned" if eff_origin == "user" else "pinned"
        with _connect(root) as conn:
            conn.execute(
                "UPDATE worker_sessions SET hygiene_state='kept', eligible_cleanup_at=0, notes=? WHERE session_key=?",
                (reason, key),
            )
        return {**base_disp, "action": "kept", "reason": reason}

    # Unsupported CLI delete (codex/claude/kimi)
    if not cap["supports_auto_delete"]:
        with _connect(root) as conn:
            conn.execute(
                "UPDATE worker_sessions SET hygiene_state='unsupported', eligible_cleanup_at=0, notes=? WHERE session_key=?",
                ("upstream CLI has no official delete command", key),
            )
        return {**base_disp, "action": "unsupported", "reason": "unsupported_backend"}

    # Veto 2: needs_input checkpoint (check BEFORE keep_on_error since needs_input != completed)
    if cfg["keep_on_needs_input"] and status == "needs_input":
        with _connect(root) as conn:
            conn.execute(
                "UPDATE worker_sessions SET hygiene_state='kept', eligible_cleanup_at=0, notes=? WHERE session_key=?",
                ("kept for linked needs_input resume", key),
            )
        return {**base_disp, "action": "kept", "reason": "needs_input"}

    # Veto 3: Error / dirty_tree / guard violation
    if cfg["keep_on_error"] and (status != "completed" or dirty_tree or guard_violation):
        with _connect(root) as conn:
            conn.execute(
                "UPDATE worker_sessions SET hygiene_state='kept', eligible_cleanup_at=0, notes=? WHERE session_key=?",
                ("kept for debugging (error/dirty_tree/guard_violation)", key),
            )
        return {**base_disp, "action": "kept", "reason": "keep_on_error"}

    # Master opt-in switch OFF (default) — still capture lightweight backup snapshot if enabled so later manual clean has full output!
    if not cfg["auto_cleanup"]:
        bp, _bs, _be, br = _ensure_pre_backup()
        with _connect(root) as conn:
            conn.execute(
                "UPDATE worker_sessions SET hygiene_state='kept', eligible_cleanup_at=0, notes=? WHERE session_key=?",
                ("auto_cleanup is disabled", key),
            )
        return {**base_disp, "action": "kept", "reason": "auto_cleanup_off", "backed_up": bool(bp), "restorable": br}

    # Auto-cleanup is ON! Pre-capture transcript backup while output/trace are in memory.
    bp, _bs, _be, br = _ensure_pre_backup()

    # Timing: after_idle (recommended) OR warm session active
    if cfg["cleanup_timing"] == "after_idle" or warm_active:
        due = now + int(cfg["idle_grace_minutes"]) * 60
        note = (
            f"cooling for {cfg['idle_grace_minutes']}m (warm cache preserved)"
            if warm_active
            else f"cooling for {cfg['idle_grace_minutes']}m before auto-cleanup"
        )
        with _connect(root) as conn:
            conn.execute(
                "UPDATE worker_sessions SET hygiene_state='cooling', eligible_cleanup_at=?, notes=? WHERE session_key=?",
                (due, note, key),
            )
        return {
            **base_disp,
            "action": "cooling",
            "reason": "warm_cache_grace" if warm_active else "idle_grace",
            "eligible_cleanup_at": due,
            "backed_up": bool(bp),
            "restorable": br,
        }

    # Timing: immediate -> delete now
    res = backup_and_cleanup_session(
        key,
        user_config=user_config,
        prompt_text=prompt_text,
        output_text=output_text,
        trace_text=trace_text,
        changed_files=changed_files,
        force=False,
        state_root=root,
    )
    if res.get("ok"):
        return {
            **base_disp,
            "action": "cleaned",
            "backed_up": bool(res.get("backed_up")),
            "restorable": bool(res.get("restorable")),
            "message": res.get("message", ""),
        }
    return {
        **base_disp,
        "action": "kept",
        "reason": res.get("reason") or "delete_failed",
        "error": res.get("message") or res.get("error") or "",
    }


def reap_due_sessions(
    *,
    user_config: dict[str, Any] | None = None,
    limit: int = 10,
    state_root: pathlib.Path | None = None,
) -> list[dict[str, Any]]:
    """Lazily clean up AO sessions whose cooling grace window has elapsed."""
    root = state_root if state_root is not None else default_state_root()
    cfg = get_hygiene_config(user_config)
    if not cfg["auto_cleanup"]:
        return []
    now = time.time()
    due_keys: list[str] = []
    with _connect(root) as conn:
        rows = conn.execute(
            """
            SELECT session_key FROM worker_sessions
            WHERE hygiene_state='cooling' AND pinned=0 AND origin='ao'
              AND eligible_cleanup_at > 0 AND eligible_cleanup_at <= ?
            ORDER BY eligible_cleanup_at ASC
            LIMIT ?
            """,
            (now, max(1, int(limit))),
        ).fetchall()
        due_keys = [str(r["session_key"]) for r in rows]
    results: list[dict[str, Any]] = []
    for k in due_keys:
        results.append(backup_and_cleanup_session(k, user_config=user_config, force=False, state_root=root))
    return results


def expire_old_backups(*, state_root: pathlib.Path | None = None) -> int:
    """Purge unpinned local backups whose retention period (default 7d) has expired."""
    root = state_root if state_root is not None else default_state_root()
    now = time.time()
    expired_count = 0
    with _connect(root) as conn:
        rows = conn.execute(
            """
            SELECT session_key, backup_path, hygiene_state FROM worker_sessions
            WHERE pinned=0 AND backup_path != '' AND backup_expires_at > 0 AND backup_expires_at <= ?
            """,
            (now,),
        ).fetchall()
        for r in rows:
            bp = str(r["backup_path"] or "")
            if bp:
                with contextlib.suppress(OSError):
                    pathlib.Path(bp).unlink(missing_ok=True)
            next_state = "purged" if r["hygiene_state"] == "backed_up" else r["hygiene_state"]
            conn.execute(
                """
                UPDATE worker_sessions
                SET hygiene_state=?, backup_path='', backup_size_bytes=0, backup_expires_at=0, backup_restorable=0
                WHERE session_key=?
                """,
                (next_state, r["session_key"]),
            )
            expired_count += 1
    return expired_count


def list_sessions(
    *,
    state_filter: str = "all",
    backend: str | None = None,
    limit: int = 100,
    state_root: pathlib.Path | None = None,
) -> list[dict[str, Any]]:
    root = state_root if state_root is not None else default_state_root()
    clauses: list[str] = []
    params: list[Any] = []
    sf = (state_filter or "all").strip().lower()
    if sf == "active":
        clauses.append("hygiene_state IN ('active', 'cooling', 'kept', 'takeover', 'unsupported')")
    elif sf == "cooling":
        clauses.append("hygiene_state = 'cooling'")
    elif sf == "backed_up":
        clauses.append("hygiene_state = 'backed_up' AND backup_path != ''")
    elif sf == "pinned":
        clauses.append("pinned = 1")
    elif sf == "purged":
        clauses.append("hygiene_state = 'purged'")
    if backend:
        clauses.append("backend = ?")
        params.append(backend.strip().lower())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(max(1, min(500, int(limit))))
    with _connect(root) as conn:
        rows = conn.execute(
            f"SELECT * FROM worker_sessions {where} ORDER BY started_at DESC LIMIT ?",
            params,
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def get_session_detail(
    session_key: str,
    *,
    include_backup: bool = True,
    state_root: pathlib.Path | None = None,
) -> dict[str, Any] | None:
    root = state_root if state_root is not None else default_state_root()
    with _connect(root) as conn:
        row = conn.execute("SELECT * FROM worker_sessions WHERE session_key=?", (session_key,)).fetchone()
    if row is None:
        return None
    rec = _row_to_dict(row)
    if include_backup and rec.get("backup_path") and os.path.isfile(rec["backup_path"]):
        try:
            with gzip.open(rec["backup_path"], "rt", encoding="utf-8", errors="replace") as gz:
                rec["backup"] = json.load(gz)
        except Exception as exc:
            rec["backup_error"] = str(exc)
    return rec


def set_session_pinned(
    session_key: str,
    pinned: bool,
    *,
    state_root: pathlib.Path | None = None,
) -> dict[str, Any]:
    root = state_root if state_root is not None else default_state_root()
    with _connect(root) as conn:
        row = conn.execute("SELECT hygiene_state FROM worker_sessions WHERE session_key=?", (session_key,)).fetchone()
        if row is None:
            return {"ok": False, "error": "session not found"}
        next_state = "kept" if (pinned and row["hygiene_state"] == "cooling") else row["hygiene_state"]
        conn.execute(
            """
            UPDATE worker_sessions
            SET pinned=?, hygiene_state=?, eligible_cleanup_at=CASE WHEN ?=1 THEN 0 ELSE eligible_cleanup_at END
            WHERE session_key=?
            """,
            (1 if pinned else 0, next_state, 1 if pinned else 0, session_key),
        )
    return {"ok": True, "session_key": session_key, "pinned": bool(pinned), "hygiene_state": next_state}


def delete_backup_now(session_key: str, *, state_root: pathlib.Path | None = None) -> dict[str, Any]:
    root = state_root if state_root is not None else default_state_root()
    with _connect(root) as conn:
        row = conn.execute("SELECT backup_path, hygiene_state FROM worker_sessions WHERE session_key=?", (session_key,)).fetchone()
        if row is None:
            return {"ok": False, "error": "session not found"}
        bp = str(row["backup_path"] or "")
        if bp:
            with contextlib.suppress(OSError):
                pathlib.Path(bp).unlink(missing_ok=True)
        next_state = "purged" if row["hygiene_state"] == "backed_up" else row["hygiene_state"]
        conn.execute(
            """
            UPDATE worker_sessions
            SET hygiene_state=?, backup_path='', backup_size_bytes=0, backup_expires_at=0, backup_restorable=0, pinned=0
            WHERE session_key=?
            """,
            (next_state, session_key),
        )
    return {"ok": True, "session_key": session_key, "hygiene_state": next_state}


def restore_session_backup(
    session_key: str,
    *,
    state_root: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Restore a backed-up session into its native CLI (opencode/pi) or build a context carry-over prompt."""
    root = state_root if state_root is not None else default_state_root()
    detail = get_session_detail(session_key, include_backup=True, state_root=root)
    if detail is None:
        return {"ok": False, "error": "session not found"}
    backup = detail.get("backup")
    if not isinstance(backup, dict):
        return {"ok": False, "error": "no local backup available for this session"}

    b = str(detail.get("backend") or "").lower()
    sid = str(detail.get("session_id") or "")
    cwd = str(detail.get("cwd") or "")

    # 1. Native lossless restore for OpenCode
    if b == "opencode" and isinstance(backup.get("vendor_export"), dict):
        binary = shutil.which("opencode") or os.path.expanduser("~/.opencode/bin/opencode")
        if binary and os.path.isfile(binary):
            fd, tmp_json = tempfile.mkstemp(prefix="ao-oc-restore-", suffix=".json")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(backup["vendor_export"], fh, ensure_ascii=False)
                proc = subprocess.run(
                    [binary, "session", "import", tmp_json],
                    cwd=cwd if cwd and os.path.isdir(cwd) else None,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=VENDOR_CLI_TIMEOUT_SEC,
                )
                if proc.returncode == 0:
                    with _connect(root) as conn:
                        conn.execute(
                            "UPDATE worker_sessions SET hygiene_state='kept', pinned=1, notes=? WHERE session_key=?",
                            ("restored to opencode via session import", session_key),
                        )
                    return {
                        "ok": True,
                        "mode": "native_restore",
                        "backend": b,
                        "session_id": sid,
                        "message": (proc.stdout or "").strip() or "Restored into OpenCode",
                    }
                return {"ok": False, "error": (proc.stderr or proc.stdout or "opencode import failed").strip()[:240]}
            finally:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_json)

    # 2. Native lossless restore for Pi private session dir
    if b == "pi" and isinstance(backup.get("pi_jsonl"), str):
        sdir = _ensure_private_dir(root / "sessions")
        target = sdir / f"restored_{_safe_filename(sid)}.jsonl"
        target.write_text(backup["pi_jsonl"], encoding="utf-8")
        _chmod_private_file(target)
        with _connect(root) as conn:
            conn.execute(
                "UPDATE worker_sessions SET hygiene_state='kept', pinned=1, vendor_artifact_path=?, notes=? WHERE session_key=?",
                (str(target), "restored to AO private pi session dir", session_key),
            )
        return {
            "ok": True,
            "mode": "native_restore",
            "backend": b,
            "session_id": sid,
            "restored_path": str(target),
            "message": f"Restored Pi session to {target}",
        }

    # 3. Context carry-over bundle for CLIs without official import (grok/claude/codex/gemini)
    carryover = (
        f"[Restored AO Worker Context | backend={b} | scene={detail.get('scene', '')} | orig_session={sid}]\n"
        f"Original task:\n{str(backup.get('prompt') or '')[:4000]}\n\n"
        f"Previous worker findings:\n{str(backup.get('output') or '')[:12000]}\n"
    )
    return {
        "ok": True,
        "mode": "context_carryover",
        "backend": b,
        "session_id": sid,
        "carryover_prompt": carryover,
        "message": (
            f"{b} CLI does not support native session import; generated a context carry-over brief "
            "so you can continue without re-scanning."
        ),
    }


def scan_unmanaged_sessions(
    *,
    backend: str | None = None,
    state_root: pathlib.Path | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Read-only scan for pre-existing headless AO sessions not yet managed in sessions.db."""
    root = state_root if state_root is not None else default_state_root()
    known_keys: set[str] = set()
    with _connect(root) as conn:
        for r in conn.execute("SELECT session_key FROM worker_sessions").fetchall():
            known_keys.add(str(r["session_key"]))

    found: list[dict[str, Any]] = []
    want = (backend or "").strip().lower()

    # 1. Scan Grok sessions with session_kind == 'headless' (strictly headless only, NEVER interactive TUI chats!)
    if not want or want == "grok":
        grok_root = pathlib.Path(os.environ.get("GROK_HOME", str(pathlib.Path.home() / ".grok"))).expanduser() / "sessions"
        if grok_root.exists():
            try:
                for bucket in grok_root.iterdir():
                    if not bucket.is_dir():
                        continue
                    decoded_cwd = urllib.parse.unquote(bucket.name)
                    is_dead_worktree = (
                        (".worktrees" in decoded_cwd or "ao-worktree-" in decoded_cwd)
                        and not os.path.exists(decoded_cwd)
                    )
                    for sdir in bucket.iterdir():
                        if not sdir.is_dir() or not _UUID_RE.match(sdir.name):
                            continue
                        sid = sdir.name
                        skey = make_session_key("grok", sid)
                        if skey in known_keys:
                            continue
                        sfile = sdir / "summary.json"
                        if not sfile.is_file():
                            continue
                        try:
                            meta = json.loads(sfile.read_text(encoding="utf-8", errors="replace"))
                        except Exception:
                            continue
                        if str(meta.get("session_kind") or "").lower() != "headless":
                            continue
                        found.append(
                            {
                                "session_key": skey,
                                "backend": "grok",
                                "session_id": sid,
                                "origin": "unmanaged_headless",
                                "cwd": str((meta.get("info") or {}).get("cwd") or decoded_cwd),
                                "title": str(meta.get("generated_title") or meta.get("session_summary") or sid[:12]),
                                "model": str(meta.get("current_model_id") or ""),
                                "updated_at": str(meta.get("updated_at") or ""),
                                "is_dead_worktree": is_dead_worktree,
                                "vendor_artifact_path": str(sfile),
                                "mtime": sfile.stat().st_mtime,
                            }
                        )
            except OSError:
                pass

    found.sort(key=lambda item: float(item.get("mtime") or 0.0), reverse=True)
    return found[: max(1, int(limit))]


def prune_sessions(
    *,
    apply: bool = False,
    include_unmanaged: bool = False,
    only_unmanaged: bool = False,
    only_dead_worktrees: bool = False,
    backend: str | None = None,
    session_keys: list[str] | None = None,
    user_config: dict[str, Any] | None = None,
    state_root: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Preview (--dry-run) or execute (--apply) safe cleanup of AO-created / unmanaged headless sessions."""
    root = state_root if state_root is not None else default_state_root()
    cfg = get_hygiene_config(user_config)
    wanted_keys = set(session_keys or [])

    candidates: list[dict[str, Any]] = []
    # 1. Managed AO sessions eligible for cleanup (skipped when only_unmanaged=True)
    if not only_unmanaged:
        for rec in list_sessions(state_filter="active", backend=backend, limit=300, state_root=root):
            if wanted_keys and rec["session_key"] not in wanted_keys:
                continue
            if rec.get("origin") == "user" or rec.get("pinned"):
                continue
            if rec.get("status") in ("running", "needs_input"):
                continue
            if rec.get("hygiene_state") == "takeover":
                continue
            if cfg["keep_on_error"] and (rec.get("status") != "completed" or rec.get("dirty_tree") or rec.get("guard_violation")):
                continue
            if not rec.get("supports_auto_delete"):
                continue
            if only_dead_worktrees:
                wt = str(rec.get("worktree_path") or rec.get("cwd") or "")
                if not wt or os.path.exists(wt):
                    continue
            candidates.append(
                {
                    "session_key": rec["session_key"],
                    "backend": rec["backend"],
                    "session_id": rec["session_id"],
                    "title": rec.get("title") or rec["session_id"][:12],
                    "cwd": rec.get("cwd", ""),
                    "source": "ao_ledger",
                    "hygiene_state": rec.get("hygiene_state", ""),
                    "vendor_artifact_path": rec.get("vendor_artifact_path", ""),
                }
            )

    # 2. Optional unmanaged headless sessions (e.g. historical Grok headless runs)
    if include_unmanaged or only_unmanaged:
        for item in scan_unmanaged_sessions(backend=backend, state_root=root, limit=300):
            if wanted_keys and item["session_key"] not in wanted_keys:
                continue
            if only_dead_worktrees and not item.get("is_dead_worktree"):
                continue
            candidates.append(
                {
                    "session_key": item["session_key"],
                    "backend": item["backend"],
                    "session_id": item["session_id"],
                    "title": item.get("title") or item["session_id"][:12],
                    "cwd": item.get("cwd", ""),
                    "source": "unmanaged_headless",
                    "is_dead_worktree": bool(item.get("is_dead_worktree")),
                    "vendor_artifact_path": item.get("vendor_artifact_path", ""),
                }
            )

    if not apply:
        return {
            "ok": True,
            "dry_run": True,
            "count": len(candidates),
            "candidates": candidates,
        }

    cleaned: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for cand in candidates:
        if cand["source"] == "ao_ledger":
            # Never bypass veto gates during batch prune!
            res = backup_and_cleanup_session(
                cand["session_key"],
                user_config=user_config,
                force=False,
                state_root=root,
            )
        else:
            # Atomic TOCTOU guard: if a live worker registered this session after scan, NEVER overwrite or delete!
            skip_race = False
            with _connect(root) as conn:
                ex = conn.execute(
                    "SELECT origin, pinned, status, hygiene_state FROM worker_sessions WHERE session_key=?",
                    (cand["session_key"],),
                ).fetchone()
                if ex is not None:
                    if ex["origin"] == "user" or ex["pinned"] or ex["status"] in ("running", "needs_input") or ex["hygiene_state"] == "takeover":
                        skip_race = True
                else:
                    now_ts = time.time()
                    conn.execute(
                        """
                        INSERT INTO worker_sessions (
                            session_key, backend, session_id, origin, cwd, title, prompt_preview,
                            status, hygiene_state, started_at, finished_at, vendor_artifact_path
                        ) VALUES (?, ?, ?, 'unmanaged_headless', ?, ?, ?, 'completed', 'kept', ?, ?, ?)
                        """,
                        (
                            cand["session_key"], cand["backend"], cand["session_id"],
                            cand.get("cwd", ""), cand.get("title", ""), cand.get("title", "")[:400],
                            now_ts, now_ts, cand.get("vendor_artifact_path", ""),
                        ),
                    )
            if skip_race:
                failed.append({"ok": False, "session_key": cand["session_key"], "skipped": True, "reason": "concurrent_active_or_protected"})
                continue
            res = backup_and_cleanup_session(
                cand["session_key"],
                user_config=user_config,
                force=False,
                state_root=root,
            )
        if res.get("ok"):
            cleaned.append(res)
        else:
            failed.append(res)

    expired_backups = expire_old_backups(state_root=root)
    return {
        "ok": True,
        "dry_run": False,
        "cleaned_count": len(cleaned),
        "failed_count": len(failed),
        "expired_backups": expired_backups,
        "backup_retention_days": cfg["backup_retention_days"],
        "cleaned": cleaned,
        "failed": failed,
    }


def build_ui_snapshot(
    *,
    user_config: dict[str, Any] | None = None,
    state_root: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Build complete Web UI snapshot for System (settings) & Activity (worker sessions)."""
    root = state_root if state_root is not None else default_state_root()
    cfg = get_hygiene_config(user_config)
    with contextlib.suppress(Exception):
        reap_due_sessions(user_config=user_config, limit=6, state_root=root)
        expire_old_backups(state_root=root)

    sessions = list_sessions(state_filter="all", limit=150, state_root=root)
    unmanaged = scan_unmanaged_sessions(state_root=root, limit=150)

    counts = {
        "total": len(sessions),
        "active": 0,
        "cooling": 0,
        "kept": 0,
        "backed_up": 0,
        "pinned": 0,
        "takeover": 0,
        "unsupported": 0,
        "unmanaged": len(unmanaged),
        "dead_worktrees": sum(1 for u in unmanaged if u.get("is_dead_worktree")),
    }
    backup_total_bytes = 0
    for s in sessions:
        st = s.get("hygiene_state", "")
        if st in ("active", "cooling", "kept", "takeover", "unsupported"):
            counts["active"] += 1
        if st in counts:
            counts[st] += 1
        if s.get("pinned"):
            counts["pinned"] += 1
        backup_total_bytes += int(s.get("backup_size_bytes") or 0)

    return {
        "config": cfg,
        "capabilities": dict(SESSION_HYGIENE_CAPABILITIES),
        "counts": counts,
        "backup_total_bytes": backup_total_bytes,
        "db_path": str(db_path(root)),
        "backups_dir": str(backups_dir(root)),
        "sessions": sessions,
        "unmanaged": unmanaged,
    }


def pre_spawn_register_safe(
    *,
    backend_name: str,
    clean_session: str | None,
    warm_reused: bool,
    effective_resume_id: str | None,
    scene: str,
    model: str,
    cwd: str,
    wt_info: dict[str, Any] | None,
    prompt: str,
    state_root: pathlib.Path,
) -> str | None:
    """Mint preallocated UUID (for grok) and best-effort register session before Popen."""
    prealloc_sid = should_preallocate_session_id(
        backend_name, clean_session=clean_session, warm_reused=warm_reused
    )
    reg_sid = prealloc_sid or clean_session or (effective_resume_id if backend_name == "pi" else None)
    if reg_sid:
        with contextlib.suppress(Exception):
            register_session_start(
                backend=backend_name,
                session_id=reg_sid,
                origin=("user" if clean_session else "ao"),
                scene=scene,
                model=model,
                cwd=cwd,
                worktree_path=str((wt_info or {}).get("worktree_root") or ""),
                prompt_preview=(prompt or "")[:400],
                preallocated=bool(prealloc_sid),
                state_root=state_root,
            )
    return prealloc_sid


def finalize_result_safe(
    res: Any,
    *,
    prompt: str,
    session_id: str | None,
    cwd: str | None,
    user_config: dict[str, Any] | None,
    state_root: pathlib.Path,
) -> dict[str, Any] | None:
    """Best-effort finalize OffloadResult into session hygiene ledger & attach disposition."""
    try:
        sid_final = getattr(res, "resume_id", None) or getattr(res, "session_id", None)
        if getattr(res, "needs_brain_decision", False):
            st = "needs_input"
        elif getattr(res, "timed_out", False):
            st = "timed_out"
        elif getattr(res, "ok", False):
            st = "completed"
        else:
            st = "failed"
        tp = getattr(res, "trace_path", None)
        trace_txt = (
            pathlib.Path(tp).read_text(encoding="utf-8", errors="replace")[:40000]
            if tp and os.path.isfile(tp)
            else ""
        )
        return finalize_session_run(
            backend=str(getattr(res, "backend", "") or ""),
            session_id=sid_final,
            origin=("user" if session_id else "ao"),
            scene=str(getattr(res, "scene", "") or ""),
            model=str(getattr(res, "model", "") or ""),
            cwd=cwd or "",
            worktree_path=str(getattr(res, "worktree_path", "") or ""),
            run_id=str(getattr(res, "run_id", "") or ""),
            status=st,
            dirty_tree=bool(getattr(res, "dirty_tree", None)),
            guard_violation=bool(getattr(res, "read_only_violation", False)),
            prompt_text=prompt or "",
            output_text=str(getattr(res, "text", "") or ""),
            trace_text=trace_txt,
            changed_files=list(getattr(res, "touched_files", None) or []),
            user_config=user_config,
            state_root=state_root,
        )
    except Exception:
        return None


def format_hygiene_receipt_segment(disposition: dict[str, Any] | None, *, lang: str = "en") -> str:
    """Short non-black-box segment appended to the ``⚡ AO:`` receipt line."""
    if not isinstance(disposition, dict) or not disposition.get("tracked"):
        return ""
    action = str(disposition.get("action") or "")
    b = str(disposition.get("backend") or "")
    days = int(disposition.get("backup_retention_days") or 7)
    grace = int(disposition.get("idle_grace_minutes") or 10)
    is_zh = str(lang or "").lower().startswith("zh")
    if action == "cleaned":
        if disposition.get("backed_up"):
            return f"会话已清理(备份{days}天)" if is_zh else f"session cleaned(bak {days}d)"
        return "会话已清理" if is_zh else "session cleaned"
    if action == "cooling":
        return f"会话{grace}m后清理" if is_zh else f"session clean in {grace}m"
    if action == "kept":
        reason = str(disposition.get("reason") or "")
        if reason == "keep_on_error":
            return "会话已保留(排障)" if is_zh else "session kept(debug)"
        if reason == "needs_input":
            return "会话已保留(待续聊)" if is_zh else "session kept(needs_input)"
        if reason == "user_owned":
            return "会话保留(用户)" if is_zh else "session kept(user)"
        if reason == "pinned":
            return "会话已固定" if is_zh else "session pinned"
        return f"会话留存于{b}" if is_zh else f"session kept in {b}"
    if action == "unsupported":
        return f"会话留存于{b}(CLI暂不支持删)" if is_zh else f"session in {b}(no CLI delete)"
    return ""


def format_hygiene_notice(
    disposition: dict[str, Any] | None,
    *,
    lang: str = "en",
) -> str:
    """Explicit non-black-box 1-line explanation rendered below the receipt."""
    if not isinstance(disposition, dict) or not disposition.get("tracked"):
        return ""
    action = str(disposition.get("action") or "")
    b = str(disposition.get("backend") or "")
    sid = str(disposition.get("session_id") or "")
    short_sid = sid[:12] if sid else ""
    days = int(disposition.get("backup_retention_days") or 7)
    grace = int(disposition.get("idle_grace_minutes") or 10)
    is_zh = str(lang or "").lower().startswith("zh")

    if action == "cleaned":
        if is_zh:
            bak_txt = f"（已本地备份，保留 {days} 天，可在 Web UI → Activity 回看/恢复）" if disposition.get("backed_up") else ""
            return (
                f"↳ 子代理会话 `{short_sid}` 已完成并从 `{b}` 侧边栏移除{bak_txt}。"
                "如希望保留原对话，请前往 Web UI → System 关闭自动清理开关。"
            )
        bak_txt = f" (backed up locally for {days}d in Web UI → Activity)" if disposition.get("backed_up") else ""
        return (
            f"↳ Worker session `{short_sid}` finished and was removed from `{b}`{bak_txt}. "
            "To keep future worker chats, disable Auto-Cleanup in Web UI → System."
        )
    if action == "cooling":
        if is_zh:
            return (
                f"↳ 子代理会话 `{short_sid}` 暂留于 `{b}`，将在 {grace} 分钟无追问后自动备份（保留 {days} 天）并移除；"
                "可在 Web UI → Activity 固定保留或去 System 调整开关。"
            )
        return (
            f"↳ Worker session `{short_sid}` kept in `{b}` for a {grace}m grace window, then auto-backed up ({days}d) & cleaned. "
            "Pin it in Web UI → Activity or adjust in System."
        )
    if action == "kept":
        reason = str(disposition.get("reason") or "")
        if reason == "keep_on_error":
            return (
                f"↳ 子代理会话 `{short_sid}` 因报错/脏现场已自动保留在 `{b}` 便于排查（Web UI → Activity 可查看或手动清理）。"
                if is_zh
                else f"↳ Worker session `{short_sid}` kept in `{b}` for debugging (error/dirty tree); manage in Web UI → Activity."
            )
        if reason == "needs_input":
            return (
                f"↳ 子代理会话 `{short_sid}` 等待续聊（needs_input），已保留在 `{b}` 中不会被自动清理。"
                if is_zh
                else f"↳ Worker session `{short_sid}` is awaiting resume (needs_input) and kept in `{b}`."
            )
        if reason == "auto_cleanup_off" and disposition.get("supports_auto_delete"):
            return (
                f"↳ 子代理会话 `{short_sid}` 保留在 `{b}` 侧边栏（自动清理默认关闭；如需自动清理并备份 7 天，请在 Web UI → System 开启）。"
                if is_zh
                else f"↳ Worker session `{short_sid}` kept in `{b}` sidebar (auto-cleanup is OFF; enable in Web UI → System to auto-backup & clean)."
            )
    if action == "unsupported":
        return (
            f"↳ 子代理会话 `{short_sid}` 保留在 `{b}`（该 CLI 暂无官方安全删除接口，已登记到 Web UI → Activity 台账）。"
            if is_zh
            else f"↳ Worker session `{short_sid}` remains in `{b}` (no official CLI delete command; tracked in Web UI → Activity)."
        )
    return ""


def format_batch_hygiene_notice(dispositions: list[dict[str, Any]], *, lang: str = "en") -> str:
    """Collapsed 1-line summary for multi-worker batches so output stays transparent without spam."""
    tracked = [d for d in dispositions if isinstance(d, dict) and d.get("tracked")]
    if not tracked:
        return ""
    if len(tracked) == 1:
        return format_hygiene_notice(tracked[0], lang=lang)
    is_zh = str(lang or "").lower().startswith("zh")
    cleaned = [d for d in tracked if d.get("action") == "cleaned"]
    cooling = [d for d in tracked if d.get("action") == "cooling"]
    kept = [d for d in tracked if d.get("action") in ("kept", "unsupported")]
    parts: list[str] = []
    if cleaned:
        days = int(cleaned[0].get("backup_retention_days") or 7)
        parts.append(f"{len(cleaned)} 个已清理(备份{days}天)" if is_zh else f"{len(cleaned)} cleaned (backed up {days}d)")
    if cooling:
        grace = int(cooling[0].get("idle_grace_minutes") or 10)
        parts.append(f"{len(cooling)} 个将在{grace}m后自动清理" if is_zh else f"{len(cooling)} cooling ({grace}m)")
    if kept:
        parts.append(f"{len(kept)} 个保留在侧边栏" if is_zh else f"{len(kept)} kept in CLI")
    if not parts:
        return ""
    joined = " · ".join(parts)
    if is_zh:
        return f"↳ 本轮共 {len(tracked)} 个子代理会话：{joined}（详见 Web UI → Activity；开关在 System）。"
    return f"↳ {len(tracked)} worker sessions: {joined} (inspect in Web UI → Activity; toggle in System)."
