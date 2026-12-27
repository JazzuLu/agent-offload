#!/usr/bin/env python3
"""Cross-CLI budget ledger for agent-offload: per-day and per-session USD/token caps (v1).

Tracks spend across all CLI backends in one shared JSON ledger
(``~/.local/state/agent-offload/budget.json`` by default), with soft
warnings and hard caps enforced by the dispatcher.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backends import default_state_root  # noqa: E402
from i18n import t  # noqa: E402
import platform_io  # noqa: E402

BUDGET_SCHEMA_VERSION = 1
BUDGET_KEEP_DAYS = 90
BUDGET_KEEP_SESSIONS = 100
BUDGET_THREAD_LOCK = threading.Lock()
DEFAULT_RESERVE_USD = 0.10
DEFAULT_RESERVE_TOKENS = 25000
_WARN_RATIO_MIN = 0.1
_WARN_RATIO_MAX = 0.99

_LIMIT_ENV_KEYS = {
    "daily_usd": "AGENT_OFFLOAD_DAILY_BUDGET_USD",
    "session_usd": "AGENT_OFFLOAD_SESSION_BUDGET_USD",
    "daily_tokens": "AGENT_OFFLOAD_DAILY_TOKEN_CAP",
    "session_tokens": "AGENT_OFFLOAD_SESSION_TOKEN_CAP",
}


def resolve_budget_path(state_dir: pathlib.Path | None = None) -> pathlib.Path:
    """Resolve the private budget.json path (sibling of the state dir)."""
    override = os.environ.get("AGENT_OFFLOAD_BUDGET_PATH")
    if override:
        return pathlib.Path(override).expanduser()
    if state_dir is not None:
        return state_dir.parent / "budget.json"
    return default_state_root() / "budget.json"


def _day_key(now: float | None = None) -> str:
    ts = time.time() if now is None else now
    return datetime.fromtimestamp(ts).astimezone().strftime("%Y-%m-%d")


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_float_env(value: str) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _parse_int_env(value: str) -> int | None:
    parsed = _parse_float_env(value)
    if parsed is None:
        return None
    return int(parsed)


def _env_overrides() -> dict[str, float | int | None]:
    return {
        "daily_usd": _parse_float_env(os.environ.get("AGENT_OFFLOAD_DAILY_BUDGET_USD", "")),
        "session_usd": _parse_float_env(os.environ.get("AGENT_OFFLOAD_SESSION_BUDGET_USD", "")),
        "daily_tokens": _parse_int_env(os.environ.get("AGENT_OFFLOAD_DAILY_TOKEN_CAP", "")),
        "session_tokens": _parse_int_env(os.environ.get("AGENT_OFFLOAD_SESSION_TOKEN_CAP", "")),
        "warn_ratio": _parse_float_env(os.environ.get("AGENT_OFFLOAD_BUDGET_WARN_RATIO", "")),
    }


def load_budget_limits(config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Resolve budget limits from config ``budget`` keys with env overrides taking priority."""
    cfg_budget = {}
    if isinstance(config, dict):
        raw = config.get("budget")
        if isinstance(raw, dict):
            cfg_budget = raw

    def _num(key: str, *, as_int: bool = False) -> float | int | None:
        env = _env_overrides().get(key)
        if env is not None:
            return int(env) if as_int else env
        raw_value = cfg_budget.get(key)
        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            return None
        if value < 0:
            return None
        return int(value) if as_int else value

    warn_ratio = _env_overrides().get("warn_ratio")
    if warn_ratio is None:
        try:
            warn_ratio = float(cfg_budget.get("warn_ratio", 0.8))
        except (TypeError, ValueError):
            warn_ratio = 0.8
    warn_ratio = min(max(warn_ratio, _WARN_RATIO_MIN), _WARN_RATIO_MAX)

    return {
        "daily_usd": _num("daily_usd"),
        "session_usd": _num("session_usd"),
        "daily_tokens": _num("daily_tokens", as_int=True),
        "session_tokens": _num("session_tokens", as_int=True),
        "warn_ratio": warn_ratio,
    }


def derive_session_key(
    cwd: str = "", explicit_session: str | None = None, now: float | None = None
) -> str:
    """Derive a stable session key: explicit id > env ids > daily fallback keyed by canonical repo path hash."""
    for candidate in (
        explicit_session,
        os.environ.get("AGENT_OFFLOAD_SESSION_ID", ""),
        os.environ.get("CLAUDE_SESSION_ID", ""),
        os.environ.get("CONVERSATION_ID", ""),
    ):
        candidate = (candidate or "").strip()
        if candidate:
            return candidate
    if cwd and str(cwd).strip():
        try:
            canon = str(pathlib.Path(cwd).expanduser().resolve())
        except OSError:
            canon = str(cwd).strip()
        cwd_hash = hashlib.sha256(canon.encode("utf-8")).hexdigest()[:10]
        return f"day:{_day_key(now)}:{cwd_hash}"
    return f"day:{_day_key(now)}:global"


def _new_backend_entry() -> dict[str, Any]:
    return {"usd": 0.0, "tokens": 0, "runs": 0, "unmetered_runs": 0}


def _empty_ledger(now: float | None = None) -> dict[str, Any]:
    ts = time.time() if now is None else now
    return {
        "v": BUDGET_SCHEMA_VERSION,
        "updated_at": ts,
        "updated_iso": _utc_iso(ts),
        "days": {},
        "sessions": {},
        "reservations": {},
    }


def _prune_reservations(ledger: dict[str, Any], now: float | None = None) -> None:
    ts = time.time() if now is None else now
    raw = ledger.get("reservations")
    if not isinstance(raw, dict):
        ledger["reservations"] = {}
        return
    expired = [
        rid
        for rid, rec in raw.items()
        if not isinstance(rec, dict) or float(rec.get("expires_at", 0.0) or 0.0) <= ts
    ]
    for rid in expired:
        raw.pop(rid, None)


def _active_reserved_totals(
    ledger: dict[str, Any],
    *,
    day: str,
    session_key: str,
    now: float | None = None,
) -> tuple[float, int, float, int]:
    """Return ``(day_usd, day_tokens, session_usd, session_tokens)`` held by active reservations."""
    _prune_reservations(ledger, now=now)
    d_usd = 0.0
    d_tok = 0
    s_usd = 0.0
    s_tok = 0
    for rec in (ledger.get("reservations") or {}).values():
        if not isinstance(rec, dict):
            continue
        r_usd = max(0.0, float(rec.get("usd", 0.0) or 0.0))
        r_tok = max(0, int(rec.get("tokens", 0) or 0))
        if rec.get("day") == day:
            d_usd += r_usd
            d_tok += r_tok
        if rec.get("session_key") == session_key:
            s_usd += r_usd
            s_tok += r_tok
    return round(d_usd, 6), d_tok, round(s_usd, 6), s_tok


def has_hard_budget_cap(limits: dict[str, Any] | None) -> bool:
    if not isinstance(limits, dict):
        return False
    return any(
        limits.get(k) is not None and float(limits.get(k) or 0) > 0
        for k in ("daily_usd", "session_usd", "daily_tokens", "session_tokens")
    )


def _prune(ledger: dict[str, Any]) -> None:
    days = ledger.get("days")
    if isinstance(days, dict) and len(days) > BUDGET_KEEP_DAYS:
        for key in sorted(days.keys())[: len(days) - BUDGET_KEEP_DAYS]:
            days.pop(key, None)
    sessions = ledger.get("sessions")
    if isinstance(sessions, dict) and len(sessions) > BUDGET_KEEP_SESSIONS:
        for key in sorted(sessions.keys(), key=lambda k: sessions[k].get("updated_at", 0.0))[
            : len(sessions) - BUDGET_KEEP_SESSIONS
        ]:
            sessions.pop(key, None)


@contextlib.contextmanager
def _budget_lock(path: pathlib.Path):
    """Cross-process exclusive lock on a persistent sibling lock file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    lock_path = path.with_name(f"{path.name}.lock")
    with platform_io.file_lock(lock_path, fail_open=False):
        yield


def _write_ledger(path: pathlib.Path, ledger: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    payload = json.dumps(ledger, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        platform_io.atomic_replace(tmp_name, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _backup_corrupt_ledger(budget_path: pathlib.Path) -> None:
    """Best-effort `.corrupt` sibling backup of a corrupt ledger before reset.

    Preserves the original bytes (with 0o600 perms) so a subsequent
    record_spend()/reserve_budget() never silently destroys corrupt spend
    history without a trace. Never raises.
    """
    try:
        backup = budget_path.with_name(f"{budget_path.name}.corrupt")
        data = budget_path.read_bytes()
        fd = os.open(str(backup), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
        except OSError:
            pass
    except (FileExistsError, OSError):
        pass


def load_ledger(budget_path: pathlib.Path) -> dict[str, Any]:
    """Load the ledger, returning a fresh v=1 ledger on missing or corrupt files."""
    corrupt = False
    try:
        raw = budget_path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        if budget_path.exists():
            corrupt = True
        data = None
    if corrupt or not isinstance(data, dict) or data.get("v") != BUDGET_SCHEMA_VERSION:
        if budget_path.exists():
            _backup_corrupt_ledger(budget_path)
        return _empty_ledger()
    ledger = _empty_ledger()
    ts = data.get("updated_at")
    ledger["updated_at"] = float(ts) if isinstance(ts, (int, float)) else time.time()
    ledger["updated_iso"] = _utc_iso(ledger["updated_at"])
    for section in ("days", "sessions", "reservations"):
        raw_section = data.get(section)
        if isinstance(raw_section, dict):
            ledger[section] = {str(k): v for k, v in raw_section.items() if isinstance(v, dict)}
    _prune_reservations(ledger)
    _prune(ledger)
    return ledger


def _apply_backend_delta(
    entry: dict[str, Any], backend: str, cost_usd: float, tokens: int, *, metered: bool = True
) -> None:
    by_backend = entry.setdefault("by_backend", {})
    sub = by_backend.setdefault(backend, _new_backend_entry())
    sub["usd"] = round(float(sub.get("usd", 0.0)) + cost_usd, 6)
    sub["tokens"] = int(sub.get("tokens", 0)) + max(0, int(tokens))
    sub["runs"] = int(sub.get("runs", 0)) + 1
    if not metered:
        sub["unmetered_runs"] = int(sub.get("unmetered_runs", 0)) + 1


def record_spend(
    *,
    backend: str,
    cost_usd: float | None,
    tokens: int,
    metered: bool | None = None,
    session_key: str | None = None,
    cwd: str = "",
    budget_path: pathlib.Path | None = None,
    now: float | None = None,
    reservation_id: str | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Record one run's cost/tokens (or unmetered/unpriced run) and release any pre-flight reservation.

    Null-safe (§6.2): when `cost_usd is None` (unpriced model), NEVER calls `float(None)`,
    always increments `unmetered_runs`, and when a hard USD cap (`daily_usd` / `session_usd`)
    is active, charges `unpriced_reserve_usd` (default `DEFAULT_RESERVE_USD`) fail-closed.
    """
    path = budget_path if budget_path is not None else resolve_budget_path()
    ts = time.time() if now is None else now
    key = derive_session_key(cwd=cwd, explicit_session=session_key, now=ts)
    backend = backend or "unknown"
    tokens = max(0, int(tokens))
    limits = load_budget_limits(config)
    has_usd_cap = bool(
        (limits.get("daily_usd") is not None and float(limits["daily_usd"]) > 0)
        or (limits.get("session_usd") is not None and float(limits["session_usd"]) > 0)
    )
    if cost_usd is None:
        is_metered = False
        cfg_b = (config or {}).get("budget") if isinstance(config, dict) else {}
        raw_res = cfg_b.get("unpriced_reserve_usd") if isinstance(cfg_b, dict) else None
        try:
            reserve_usd = max(0.0, float(raw_res)) if raw_res is not None else DEFAULT_RESERVE_USD
        except (TypeError, ValueError):
            reserve_usd = DEFAULT_RESERVE_USD
        cost = reserve_usd if has_usd_cap else 0.0
    else:
        cost = max(0.0, float(cost_usd))
        is_metered = bool(tokens > 0 or cost > 0.0) if metered is None else bool(metered)
    day = _day_key(ts)
    with BUDGET_THREAD_LOCK, _budget_lock(path):
        ledger = load_ledger(path)
        if reservation_id:
            (ledger.get("reservations") or {}).pop(str(reservation_id), None)
        _prune_reservations(ledger, now=ts)
        day_entry = ledger["days"].setdefault(day, {"usd": 0.0, "tokens": 0, "runs": 0, "unmetered_runs": 0})
        session_entry = ledger["sessions"].setdefault(
            key,
            {"usd": 0.0, "tokens": 0, "runs": 0, "unmetered_runs": 0, "updated_at": ts},
        )
        for entry in (day_entry, session_entry):
            entry["usd"] = round(float(entry.get("usd", 0.0)) + cost, 6)
            entry["tokens"] = int(entry.get("tokens", 0)) + tokens
            entry["runs"] = int(entry.get("runs", 0)) + 1
            if not is_metered:
                entry["unmetered_runs"] = int(entry.get("unmetered_runs", 0)) + 1
            entry["updated_at"] = ts
            _apply_backend_delta(entry, backend, cost, tokens, metered=is_metered)
        ledger["updated_at"] = ts
        ledger["updated_iso"] = _utc_iso(ts)
        _prune(ledger)
        _write_ledger(path, ledger)
    return {"ok": True, "day_key": day, "session_key": key, "metered": is_metered, "budget_path": str(path)}


def reserve_budget(
    config: dict[str, Any] | None = None,
    *,
    session_key: str | None = None,
    cwd: str = "",
    budget_path: pathlib.Path | None = None,
    now: float | None = None,
    estimated_usd: float | None = None,
    estimated_tokens: int | None = None,
    unmetered: bool = False,
    ttl_sec: float = 300.0,
) -> dict[str, Any]:
    """Atomically check caps (including active in-flight reservations) and reserve headroom (#27).

    Prevents concurrent MCP/CLI workers from simultaneously bypassing a hard budget cap.
    When no hard cap is configured, performs a read-only check with zero disk writes.
    """
    path = budget_path if budget_path is not None else resolve_budget_path()
    ts = time.time() if now is None else now
    limits = load_budget_limits(config)
    key = derive_session_key(cwd=cwd, explicit_session=session_key, now=ts)
    day = _day_key(ts)
    hard_cap = has_hard_budget_cap(limits)

    with BUDGET_THREAD_LOCK, _budget_lock(path):
        ledger = load_ledger(path)
        d_res_usd, d_res_tok, s_res_usd, s_res_tok = _active_reserved_totals(
            ledger, day=day, session_key=key, now=ts
        )
        daily_view = _bucket_view(ledger["days"].get(day))
        session_view = _bucket_view(ledger["sessions"].get(key))

        daily_ok, daily_warn, daily_block = _cap_check(
            daily_view["usd"] + d_res_usd,
            daily_view["tokens"] + d_res_tok,
            limits,
            "daily",
        )
        session_ok, session_warn, session_block = _cap_check(
            session_view["usd"] + s_res_usd,
            session_view["tokens"] + s_res_tok,
            limits,
            "session",
        )
        warnings = daily_warn + session_warn
        block = daily_block or session_block
        has_usd_cap = bool(
            (limits.get("daily_usd") is not None and float(limits["daily_usd"]) > 0)
            or (limits.get("session_usd") is not None and float(limits["session_usd"]) > 0)
        )
        cfg_b = (config or {}).get("budget") if isinstance(config, dict) else {}
        raw_max_unm = cfg_b.get("max_unmetered_runs") if isinstance(cfg_b, dict) else None
        try:
            max_unm = int(raw_max_unm) if raw_max_unm is not None else None
        except (TypeError, ValueError):
            max_unm = None
        if not block and has_usd_cap and max_unm is not None and max_unm >= 0:
            active_res = ledger.get("reservations") or {}
            d_inflight = sum(
                1 for r in active_res.values() if isinstance(r, dict) and r.get("unmetered") is True and r.get("day") == day
            )
            s_inflight = sum(
                1 for r in active_res.values() if isinstance(r, dict) and r.get("unmetered") is True and r.get("session_key") == key
            )
            if int(daily_view.get("unmetered_runs") or 0) + d_inflight >= max_unm:
                block = f"daily max_unmetered_runs ({int(daily_view['unmetered_runs']) + d_inflight}/{max_unm}) reached under active USD cap"
                daily_ok = False
            elif int(session_view.get("unmetered_runs") or 0) + s_inflight >= max_unm:
                block = f"session max_unmetered_runs ({int(session_view['unmetered_runs']) + s_inflight}/{max_unm}) reached under active USD cap"
                session_ok = False
        if not (daily_ok and session_ok):
            return {
                "allowed": False,
                "reservation_id": None,
                "warnings": warnings,
                "hard_block_reason": block,
                "daily": daily_view,
                "session": session_view,
                "limits": limits,
                "day_key": day,
                "session_key": key,
            }

        res_id: str | None = None
        if hard_cap:
            raw_unp_res = cfg_b.get("unpriced_reserve_usd") if isinstance(cfg_b, dict) else None
            try:
                unp_res_usd = max(0.0, float(raw_unp_res)) if raw_unp_res is not None else DEFAULT_RESERVE_USD
            except (TypeError, ValueError):
                unp_res_usd = DEFAULT_RESERVE_USD
            rem_usd_vals: list[float] = []
            if limits.get("daily_usd") and float(limits["daily_usd"]) > 0:
                rem_usd_vals.append(max(0.0, float(limits["daily_usd"]) - (daily_view["usd"] + d_res_usd)))
            if limits.get("session_usd") and float(limits["session_usd"]) > 0:
                rem_usd_vals.append(max(0.0, float(limits["session_usd"]) - (session_view["usd"] + s_res_usd)))
            if rem_usd_vals:
                floor_usd = max(DEFAULT_RESERVE_USD, unp_res_usd)
                if estimated_usd is None or float(estimated_usd) <= 0.0:
                    est_u = floor_usd
                else:
                    est_u = float(estimated_usd)
                hold_usd = round(min(min(rem_usd_vals), est_u), 6)
            else:
                hold_usd = 0.0

            rem_tok_vals: list[int] = []
            if limits.get("daily_tokens") and int(limits["daily_tokens"]) > 0:
                rem_tok_vals.append(max(0, int(limits["daily_tokens"]) - (daily_view["tokens"] + d_res_tok)))
            if limits.get("session_tokens") and int(limits["session_tokens"]) > 0:
                rem_tok_vals.append(max(0, int(limits["session_tokens"]) - (session_view["tokens"] + s_res_tok)))
            if rem_tok_vals:
                est_t = DEFAULT_RESERVE_TOKENS if estimated_tokens is None else max(0, int(estimated_tokens))
                hold_tok = min(min(rem_tok_vals), est_t)
            else:
                hold_tok = 0

            res_id = uuid.uuid4().hex[:12]
            ledger.setdefault("reservations", {})[res_id] = {
                "day": day,
                "session_key": key,
                "usd": hold_usd,
                "tokens": hold_tok,
                "unmetered": bool(unmetered),
                "pid": os.getpid(),
                "created_at": ts,
                "expires_at": ts + max(30.0, float(ttl_sec)),
            }
            ledger["updated_at"] = ts
            ledger["updated_iso"] = _utc_iso(ts)
            _write_ledger(path, ledger)

        return {
            "allowed": True,
            "reservation_id": res_id,
            "warnings": warnings,
            "hard_block_reason": None,
            "daily": daily_view,
            "session": session_view,
            "limits": limits,
            "day_key": day,
            "session_key": key,
        }


def release_budget_reservation(
    reservation_id: str | None,
    *,
    budget_path: pathlib.Path | None = None,
    now: float | None = None,
) -> bool:
    """Release an unused pre-flight budget reservation (e.g. on policy/config error or cancellation)."""
    if not reservation_id:
        return False
    path = budget_path if budget_path is not None else resolve_budget_path()
    ts = time.time() if now is None else now
    with BUDGET_THREAD_LOCK, _budget_lock(path):
        ledger = load_ledger(path)
        removed = (ledger.get("reservations") or {}).pop(str(reservation_id), None) is not None
        _prune_reservations(ledger, now=ts)
        if removed:
            ledger["updated_at"] = ts
            ledger["updated_iso"] = _utc_iso(ts)
            _write_ledger(path, ledger)
        return removed


def _bucket_view(entry: dict[str, Any] | None) -> dict[str, Any]:
    entry = entry if isinstance(entry, dict) else {}
    return {
        "usd": float(entry.get("usd", 0.0)),
        "tokens": int(entry.get("tokens", 0)),
        "runs": int(entry.get("runs", 0)),
        "unmetered_runs": int(entry.get("unmetered_runs", 0)),
        "by_backend": {
            str(b): {
                "usd": float(v.get("usd", 0.0)),
                "tokens": int(v.get("tokens", 0)),
                "runs": int(v.get("runs", 0)),
                "unmetered_runs": int(v.get("unmetered_runs", 0)),
            }
            for b, v in (entry.get("by_backend") or {}).items()
            if isinstance(v, dict)
        },
    }


def _cap_check(spent_usd: float, spent_tokens: int, limits: dict[str, Any], scope: str) -> tuple[bool, list[str], str | None]:
    warnings: list[str] = []
    block: str | None = None
    usd_cap = limits.get(f"{scope}_usd")
    token_cap = limits.get(f"{scope}_tokens")
    warn_ratio = limits.get("warn_ratio", 0.8)
    label = "daily" if scope == "daily" else "session"
    reset_arg = "today" if scope == "daily" else "session"
    if usd_cap is not None and usd_cap > 0:
        cap = float(usd_cap)
        if spent_usd >= cap:
            block = (
                f"[BUDGET_EXCEEDED] {label} spend ${spent_usd:.4f} >= cap ${cap:.2f}; "
                f"run 'python3 scripts/offload.py budget --reset {reset_arg}' or raise budget.{scope}_usd in config"
            )
        elif spent_usd >= cap * warn_ratio:
            warnings.append(
                f"[BUDGET_WARNING] {label} spend ${spent_usd:.4f} >= {warn_ratio:.0%} of ${cap:.2f} cap"
            )
    if token_cap is not None and token_cap > 0:
        cap = int(token_cap)
        if spent_tokens >= cap:
            tok_msg = (
                f"[BUDGET_EXCEEDED] {label} tokens {spent_tokens} >= cap {cap}; "
                f"run 'python3 scripts/offload.py budget --reset {reset_arg}' or raise budget.{scope}_tokens in config"
            )
            block = block or tok_msg
        elif spent_tokens >= cap * warn_ratio:
            warnings.append(
                f"[BUDGET_WARNING] {label} tokens {spent_tokens} >= {warn_ratio:.0%} of {cap} token cap"
            )
    return block is None, warnings, block


def check_budget(
    config: dict[str, Any] | None = None,
    *,
    session_key: str | None = None,
    cwd: str = "",
    budget_path: pathlib.Path | None = None,
    now: float | None = None,
    extra_usd: float = 0.0,
    extra_tokens: int = 0,
) -> dict[str, Any]:
    """Evaluate daily/session spend against configured caps; returns allow/block decision."""
    path = budget_path if budget_path is not None else resolve_budget_path()
    ts = time.time() if now is None else now
    limits = load_budget_limits(config)
    key = derive_session_key(cwd=cwd, explicit_session=session_key, now=ts)
    day = _day_key(ts)
    ledger = load_ledger(path)
    d_res_usd, d_res_tok, s_res_usd, s_res_tok = _active_reserved_totals(
        ledger, day=day, session_key=key, now=ts
    )
    daily_view = _bucket_view(ledger["days"].get(day))
    session_view = _bucket_view(ledger["sessions"].get(key))
    pad_usd = max(0.0, float(extra_usd or 0.0))
    pad_tok = max(0, int(extra_tokens or 0))
    daily_ok, daily_warn, daily_block = _cap_check(
        daily_view["usd"] + d_res_usd + pad_usd, daily_view["tokens"] + d_res_tok + pad_tok, limits, "daily"
    )
    session_ok, session_warn, session_block = _cap_check(
        session_view["usd"] + s_res_usd + pad_usd, session_view["tokens"] + s_res_tok + pad_tok, limits, "session"
    )
    warnings = daily_warn + session_warn
    block = daily_block or session_block
    return {
        "allowed": daily_ok and session_ok,
        "warnings": warnings,
        "hard_block_reason": block,
        "daily": daily_view,
        "session": session_view,
        "limits": limits,
        "day_key": day,
        "session_key": key,
    }


def get_budget_summary(
    config: dict[str, Any] | None = None,
    *,
    session_key: str | None = None,
    cwd: str = "",
    budget_path: pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Summarize current day/session spend, limits, and recent ledger history."""
    path = budget_path if budget_path is not None else resolve_budget_path()
    ts = time.time() if now is None else now
    key = derive_session_key(cwd=cwd, explicit_session=session_key, now=ts)
    day = _day_key(ts)
    ledger = load_ledger(path)
    recent_days = sorted(ledger["days"].keys())[-7:]
    return {
        "budget_path": str(path),
        "day_key": day,
        "session_key": key,
        "daily": _bucket_view(ledger["days"].get(day)),
        "session": _bucket_view(ledger["sessions"].get(key)),
        "limits": load_budget_limits(config),
        "recent_days": {
            d: {
                "usd": float(ledger["days"][d].get("usd", 0.0)),
                "tokens": int(ledger["days"][d].get("tokens", 0)),
                "runs": int(ledger["days"][d].get("runs", 0)),
                "unmetered_runs": int(ledger["days"][d].get("unmetered_runs", 0)),
            }
            for d in recent_days
        },
        "active_sessions": len(ledger["sessions"]),
        "updated_iso": ledger.get("updated_iso", ""),
    }


def format_budget_report(
    summary: dict[str, Any], *, as_json: bool = False, lang: str = "en"
) -> str:
    """Render a budget summary as JSON or a human-readable multi-line report."""
    if as_json:
        return json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True)
    daily = summary.get("daily") or {}
    session = summary.get("session") or {}
    limits = summary.get("limits") or {}
    lines = [
        t("budget.title", lang),
        t("budget.ledger", lang, path=summary.get("budget_path", "?")),
        t(
            "budget.day",
            lang,
            key=summary.get("day_key", "?"),
            usd=float(daily.get("usd", 0.0)),
            tokens=int(daily.get("tokens", 0)),
            runs=int(daily.get("runs", 0)),
        ),
        t(
            "budget.session",
            lang,
            key=summary.get("session_key", "?"),
            usd=float(session.get("usd", 0.0)),
            tokens=int(session.get("tokens", 0)),
            runs=int(session.get("runs", 0)),
        ),
        t(
            "budget.limits",
            lang,
            limits=", ".join(
                f"{k}={limits[k]}" if limits.get(k) is not None else f"{k}=none"
                for k in ("daily_usd", "session_usd", "daily_tokens", "session_tokens", "warn_ratio")
            ),
        ),
    ]
    by_backend = daily.get("by_backend") or {}
    if by_backend:
        lines.append(t("budget.by_backend", lang))
        for name in sorted(by_backend):
            sub = by_backend[name]
            line = t(
                "budget.entry",
                lang,
                name=name,
                usd=float(sub.get("usd", 0.0)),
                tokens=int(sub.get("tokens", 0)),
                runs=int(sub.get("runs", 0)),
            )
            unm_b = int(sub.get("unmetered_runs", 0))
            if unm_b > 0:
                line += "  " + t("budget.unmetered_tag", lang, count=unm_b)
            lines.append(line)
    daily_unm = int(daily.get("unmetered_runs", 0))
    session_unm = int(session.get("unmetered_runs", 0))
    if daily_unm > 0 or session_unm > 0:
        lines.append(t("budget.unmetered_warn", lang, daily=daily_unm, session=session_unm))
    recent = summary.get("recent_days") or {}
    if recent:
        lines.append(t("budget.recent", lang))
        for d in sorted(recent):
            sub = recent[d]
            line = t(
                "budget.entry",
                lang,
                name=d,
                usd=float(sub.get("usd", 0.0)),
                tokens=int(sub.get("tokens", 0)),
                runs=int(sub.get("runs", 0)),
            )
            unm_d = int(sub.get("unmetered_runs", 0))
            if unm_d > 0:
                line += "  " + t("budget.unmetered_tag", lang, count=unm_d)
            lines.append(line)
    return "\n".join(lines)


def reset_budget(
    *,
    scope: str = "today",
    session_key: str | None = None,
    cwd: str = "",
    budget_path: pathlib.Path | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Reset ledger buckets: scope in {"today", "daily", "session", "all"}."""
    if scope == "daily":
        scope = "today"
    if scope not in ("today", "session", "all"):
        raise ValueError(f"invalid reset scope: {scope!r}")
    path = budget_path if budget_path is not None else resolve_budget_path()
    ts = time.time() if now is None else now
    key = derive_session_key(cwd=cwd, explicit_session=session_key, now=ts)
    day = _day_key(ts)
    with BUDGET_THREAD_LOCK, _budget_lock(path):
        ledger = load_ledger(path)
        if scope in ("today", "all"):
            ledger["days"].pop(day, None)
        if scope in ("session", "all"):
            ledger["sessions"].pop(key, None)
        if scope == "all":
            ledger["days"].clear()
            ledger["sessions"].clear()
        ledger["updated_at"] = ts
        ledger["updated_iso"] = _utc_iso(ts)
        _write_ledger(path, ledger)
    return {"ok": True, "scope": scope, "day_key": day, "session_key": key, "budget_path": str(path)}


def record_event_budget_safe(
    event: dict[str, Any],
    *,
    state_dir: pathlib.Path,
    session_key: str | None = None,
    cwd: str | None = None,
    reservation_id: str | None = None,
    config: dict[str, Any] | None = None,
) -> None:
    """Record budget spend or release reservation from an audit event without raising."""
    try:
        bpath = resolve_budget_path(state_dir)
        if event.get("event") != "run":
            if reservation_id:
                release_budget_reservation(reservation_id, budget_path=bpath)
            return
        tokens = int(((event.get("worker_tokens") or {}).get("total")) or 0)
        raw_wc = event.get("worker_cost_usd")
        cost_usd = None if raw_wc is None else float(raw_wc)
        outcome = str(event.get("outcome") or "")
        if (
            tokens == 0
            and (cost_usd is None or cost_usd == 0.0)
            and outcome in ("circuit_breaker_tripped", "config_error", "max_rounds_exceeded")
        ):
            if reservation_id:
                release_budget_reservation(reservation_id, budget_path=bpath)
            return
        backend_name = str(event.get("backend") or "unknown")
        raw_metered = event.get("metered")
        metered = (
            bool(tokens > 0 or (cost_usd is not None and cost_usd > 0.0))
            if raw_metered is None
            else bool(raw_metered)
        )
        record_spend(
            backend=backend_name,
            cost_usd=cost_usd,
            tokens=tokens,
            metered=metered,
            session_key=session_key,
            cwd=os.path.abspath(cwd or os.getcwd()),
            budget_path=bpath,
            reservation_id=reservation_id,
            config=config,
        )
    except Exception:
        pass
