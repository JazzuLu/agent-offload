#!/usr/bin/env python3
r"""Zero-dependency, cache-first auto update check & restart detector (agent-offload #82).

Leaf module invariants (enforced by tests/test_architecture.py):
- Only stdlib + sibling leaf modules ``backends`` and ``platform_io``.
- NEVER imported by ``scripts/pre_tool_guard.py`` (PreToolUse hot path excluded).
- Hot-path checks read ONLY local cache + on-disk ``plugin.json`` (<2ms, zero network).
- Remote check resolves ONLY the GitHub ``/releases/latest`` ``Location`` redirect header
  against strict 3-part SemVer ``^v?(\d+)\.(\d+)\.(\d+)$`` — zero remote body parsing,
  zero untrusted strings interpolated into Brain-visible output.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import backends  # noqa: E402
import platform_io  # noqa: E402

# Capture UNRESOLVED launch root at import time so symlink flips
# (e.g. ~/.gemini/config/plugins/agent-offload -> newer release) are detected on disk.
DEFAULT_LAUNCH_ROOT = pathlib.Path(__file__).parent.parent

RELEASE_LATEST_URL = "https://github.com/JazzuLu/agent-offload/releases/latest"
RELEASE_TAG_PREFIX = "https://github.com/JazzuLu/agent-offload/releases/tag/"
SEMVER_RE = re.compile(r"^v?([0-9]+)\.([0-9]+)\.([0-9]+)$")

CACHE_SCHEMA_VERSION = 1
UPGRADE_STATE_SCHEMA_VERSION = 1
CACHE_FILENAME = "update_check.json"
LOCK_FILENAME = "update_check.lock"
DEBOUNCE_FILENAME = "update_check.debounce"
UPGRADE_STATE_FILENAME = "auto_upgrade.json"
UPGRADE_LOCK_FILENAME = "auto_upgrade.lock"
UPGRADE_DEBOUNCE_FILENAME = "auto_upgrade.debounce"

SUCCESS_TTL_SEC = 12 * 3600
ERROR_BACKOFF_SEC = 3600
REFRESH_DEBOUNCE_SEC = 60
UPGRADE_DEBOUNCE_SEC = 120
HTTP_TIMEOUT_SEC = 3.0

EXPLICIT_OPT_OUT_VARS = ("AGENT_OFFLOAD_NO_UPDATE_CHECK",)
AUTO_UPDATE_ENV_VAR = "AGENT_OFFLOAD_AUTO_UPDATE"
PLUGINS_AUTO_UPDATE_ENV_VAR = "AGENT_OFFLOAD_PLUGINS_AUTO_UPDATE"
AUTO_NO_NETWORK_VARS = ("DO_NOT_TRACK", "CI", "GITHUB_ACTIONS", "PYTEST_CURRENT_TEST")
VALID_UPDATE_MODES = ("auto", "notify", "off")
CHANGELOG_TAG_URL_TEMPLATE = "https://github.com/JazzuLu/agent-offload/releases/tag/v{version}"

_THREAD_LOCK = threading.Lock()
_LAST_THREAD_SPAWN: dict[str, float] = {}


def _is_truthy(val: str | None) -> bool:
    if val is None:
        return False
    low = val.strip().lower()
    return low not in ("", "0", "false", "no", "off")


def parse_semver(raw: str | None) -> tuple[int, int, int] | None:
    """Strictly parse 3-part SemVer ``vX.Y.Z`` or ``X.Y.Z`` (rejects prereleases/garbage)."""
    if not isinstance(raw, str):
        return None
    m = SEMVER_RE.match(raw.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def normalize_semver(raw: str | None) -> str | None:
    parsed = parse_semver(raw)
    if parsed is None:
        return None
    return f"{parsed[0]}.{parsed[1]}.{parsed[2]}"


def is_newer(candidate: str | None, current: str | None) -> bool:
    """Return True iff both are valid strict 3-part SemVer and candidate > current."""
    c_ver = parse_semver(candidate)
    cur_ver = parse_semver(current)
    if c_ver is None or cur_ver is None:
        return False
    return c_ver > cur_ver


def resolve_state_dir(state_dir: str | pathlib.Path | None = None) -> pathlib.Path:
    if state_dir is not None:
        return pathlib.Path(state_dir).expanduser()
    env_override = os.environ.get("AGENT_OFFLOAD_STATE_DIR")
    if env_override:
        return pathlib.Path(env_override).expanduser()
    return backends.default_state_root() / "state"


def read_disk_plugin_version(launch_root: str | pathlib.Path | None = None) -> str | None:
    """Read ``plugin.json`` from the un-resolved launch root (symlink-flip safe)."""
    root = pathlib.Path(launch_root) if launch_root is not None else DEFAULT_LAUNCH_ROOT
    p = root / "plugin.json"
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        return normalize_semver(str(data.get("version") or ""))
    except Exception:
        return None


def is_git_checkout(launch_root: str | pathlib.Path | None = None) -> bool:
    root = pathlib.Path(launch_root) if launch_root is not None else DEFAULT_LAUNCH_ROOT
    try:
        return (root / ".git").exists()
    except OSError:
        return False


def _load_config_safe(config: dict[str, Any] | None = None) -> dict[str, Any]:
    if config is not None:
        return config
    try:
        loaded = backends.load_user_config()
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def resolve_update_mode(
    config: dict[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """Resolve effective update mode: ``'auto'`` | ``'notify'`` | ``'off'`` (default ``'notify'``).

    Precedence:
    1. ``AGENT_OFFLOAD_NO_UPDATE_CHECK`` truthy -> ``'off'``.
    2. ``config.update_check.enabled is False`` or ``mode == 'off'`` -> ``'off'``.
    3. ``AGENT_OFFLOAD_AUTO_UPDATE`` env override (truthy -> ``'auto'``, falsey -> ``'notify'``).
    4. ``config.update_check.mode`` if valid, else ``'notify'``.
    """
    e = env if env is not None else os.environ
    for var in EXPLICIT_OPT_OUT_VARS:
        if _is_truthy(e.get(var)):
            return "off"
    cfg = _load_config_safe(config)
    uc = cfg.get("update_check")
    mode = "notify"
    if isinstance(uc, dict):
        if uc.get("enabled") is False:
            return "off"
        raw_mode = str(uc.get("mode") or "").strip().lower()
        if raw_mode in VALID_UPDATE_MODES:
            if raw_mode == "off":
                return "off"
            mode = raw_mode
    raw_env = e.get(AUTO_UPDATE_ENV_VAR)
    if raw_env is not None and raw_env.strip() != "":
        return "auto" if _is_truthy(raw_env) else "notify"
    return mode


def is_explicitly_disabled(
    config: dict[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> bool:
    """True when user explicitly disabled update reminders via env var or config.json."""
    return resolve_update_mode(config=config, env=env) == "off"


def is_auto_upgrade_enabled(
    config: dict[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> bool:
    """True when seamless background auto-upgrade is enabled and network checks are allowed."""
    return resolve_update_mode(config=config, env=env) == "auto" and not is_remote_check_disabled(
        config=config, env=env
    )


def resolve_plugins_auto_update(
    config: dict[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Resolve whether installed non-dev plugins should also auto-upgrade (default ``True``)."""
    e = env if env is not None else os.environ
    raw_env = e.get(PLUGINS_AUTO_UPDATE_ENV_VAR)
    if raw_env is not None and raw_env.strip() != "":
        return _is_truthy(raw_env)
    cfg = _load_config_safe(config)
    uc = cfg.get("update_check")
    if isinstance(uc, dict) and "plugins_auto_update" in uc:
        return bool(uc.get("plugins_auto_update"))
    return True


def is_remote_check_disabled(
    config: dict[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> bool:
    """True when remote network probing is disabled (explicit opt-out, CI, DO_NOT_TRACK, pytest)."""
    if is_explicitly_disabled(config=config, env=env):
        return True
    e = env if env is not None else os.environ
    for var in AUTO_NO_NETWORK_VARS:
        if _is_truthy(e.get(var)):
            return True
    return False


def is_version_snoozed(
    version: str,
    config: dict[str, Any] | None = None,
) -> bool:
    norm = normalize_semver(version)
    if not norm:
        return False
    cfg = _load_config_safe(config)
    uc = cfg.get("update_check")
    if not isinstance(uc, dict):
        return False
    if normalize_semver(str(uc.get("snooze_version") or "")) == norm:
        return True
    snoozed = uc.get("snoozed_versions")
    if isinstance(snoozed, list):
        return any(normalize_semver(str(v or "")) == norm for v in snoozed)
    return False


def _atomic_write_json(path: pathlib.Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        if os.name == "posix":
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        platform_io.atomic_replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_cache(state_dir: str | pathlib.Path | None = None) -> dict[str, Any] | None:
    st_dir = resolve_state_dir(state_dir)
    cache_path = st_dir / CACHE_FILENAME
    if not cache_path.is_file():
        return None
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        return raw
    except Exception:
        return None


def save_cache(
    payload: dict[str, Any],
    *,
    state_dir: str | pathlib.Path | None = None,
) -> pathlib.Path:
    st_dir = resolve_state_dir(state_dir)
    st_dir.mkdir(parents=True, exist_ok=True)
    lock_path = st_dir / LOCK_FILENAME
    cache_path = st_dir / CACHE_FILENAME
    with platform_io.file_lock(lock_path, fail_open=True):
        _atomic_write_json(cache_path, payload)
    return cache_path


def load_upgrade_state(state_dir: str | pathlib.Path | None = None) -> dict[str, Any] | None:
    """Read local ``auto_upgrade.json`` state/notice file (<1ms, zero network)."""
    st_dir = resolve_state_dir(state_dir)
    path = st_dir / UPGRADE_STATE_FILENAME
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        return raw
    except Exception:
        return None


def save_upgrade_state(
    payload: dict[str, Any],
    *,
    state_dir: str | pathlib.Path | None = None,
    preserve_notified: bool = True,
) -> pathlib.Path:
    """Atomically persist ``auto_upgrade.json`` under an exclusive metadata lock.

    When ``preserve_notified=True``, re-reads the latest on-disk ``pending_notice``
    inside the lock so a concurrent ``mark_upgrade_notified()`` from CLI/MCP is
    never clobbered by a stale snapshot unless a brand-new upgrade version replaces it.
    """
    st_dir = resolve_state_dir(state_dir)
    st_dir.mkdir(parents=True, exist_ok=True)
    lock_path = st_dir / LOCK_FILENAME
    state_path = st_dir / UPGRADE_STATE_FILENAME
    with platform_io.file_lock(lock_path, fail_open=False):
        merged = dict(payload)
        if preserve_notified and state_path.is_file():
            try:
                disk_raw = json.loads(state_path.read_text(encoding="utf-8"))
            except Exception:
                disk_raw = None
            if isinstance(disk_raw, dict):
                disk_pn = disk_raw.get("pending_notice")
                new_pn = merged.get("pending_notice")
                if isinstance(disk_pn, dict):
                    disk_to = normalize_semver(str(disk_pn.get("to_version") or ""))
                    disk_from = normalize_semver(str(disk_pn.get("from_version") or ""))
                    new_to = normalize_semver(str(new_pn.get("to_version") or "")) if isinstance(new_pn, dict) else None
                    new_from = normalize_semver(str(new_pn.get("from_version") or "")) if isinstance(new_pn, dict) else None
                    try:
                        disk_ts = float(disk_pn.get("upgraded_at") or 0.0)
                        new_ts = float(new_pn.get("upgraded_at") or 0.0) if isinstance(new_pn, dict) else 0.0
                    except (TypeError, ValueError):
                        disk_ts, new_ts = 0.0, 0.0
                    # Preserve concurrent notified=True when targeting the same notice event
                    # or when this write isn't introducing a strictly newer upgrade notice.
                    if new_pn is None:
                        merged["pending_notice"] = disk_pn
                    elif disk_pn.get("notified") is True and new_ts <= disk_ts and (not new_to or not disk_to or not is_newer(new_to, disk_to)):
                        merged["pending_notice"] = disk_pn
                    elif disk_to and new_to and is_newer(disk_to, new_to):
                        merged["pending_notice"] = disk_pn
                    elif (
                        isinstance(new_pn, dict)
                        and not disk_pn.get("notified")
                        and disk_to
                        and disk_from
                        and is_newer(disk_to, disk_from)
                        and new_to == disk_to
                        and (not new_from or not is_newer(new_to, new_from))
                    ):
                        # Plugins-only update while an unnotified core upgrade notice is still pending:
                        # preserve the core from_version->to_version span and merge upgraded plugins.
                        combined = dict(disk_pn)
                        seen_plugs: dict[str, dict[str, Any]] = {}
                        for p in (disk_pn.get("plugins") or []):
                            if isinstance(p, dict) and p.get("id"):
                                seen_plugs[str(p["id"])] = p
                        for p in (new_pn.get("plugins") or []):
                            if isinstance(p, dict) and p.get("id"):
                                seen_plugs[str(p["id"])] = p
                        combined["plugins"] = list(seen_plugs.values())
                        seen_esc: dict[str, Any] = {}
                        for item in (disk_pn.get("escalations_blocked") or []) + (new_pn.get("escalations_blocked") or []):
                            key = str(item.get("id") if isinstance(item, dict) else item)
                            if key:
                                seen_esc[key] = item
                        combined["escalations_blocked"] = list(seen_esc.values())
                        combined["upgraded_at"] = max(disk_ts, new_ts)
                        merged["pending_notice"] = combined
        _atomic_write_json(state_path, merged)
    return state_path


def mark_upgrade_notified(
    to_version: str,
    *,
    state_dir: str | pathlib.Path | None = None,
    now: float | None = None,
) -> bool:
    """Mark the pending post-upgrade notice for ``to_version`` as notified (idempotent, atomic)."""
    norm_to = normalize_semver(to_version)
    if not norm_to:
        return False
    ts = float(now if now is not None else time.time())
    st_dir = resolve_state_dir(state_dir)
    state_path = st_dir / UPGRADE_STATE_FILENAME
    if not state_path.is_file():
        return False
    lock_path = st_dir / LOCK_FILENAME
    try:
        with platform_io.file_lock(lock_path, fail_open=False):
            raw = json.loads(state_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return False
            pn = raw.get("pending_notice")
            if not isinstance(pn, dict):
                return False
            if normalize_semver(str(pn.get("to_version") or "")) != norm_to:
                return False
            if pn.get("notified") is True:
                return False
            pn["notified"] = True
            pn["notified_at"] = round(ts, 3)
            _atomic_write_json(state_path, raw)
            return True
    except Exception:
        return False


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Capture HTTP 3xx Location header without following redirect or reading HTML body."""

    def __init__(self) -> None:
        self.location: str | None = None

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        loc = headers.get("Location") or headers.get("location") or newurl
        if loc:
            # Resolve relative Location headers against the original request URL.
            loc = urllib.parse.urljoin(str(req.full_url) if req is not None else "", str(loc))
        self.location = str(loc) if loc else None
        return None


def parse_release_tag_from_location(location: str | None) -> str | None:
    """Strictly extract ``X.Y.Z`` from a GitHub release redirect ``Location`` header."""
    if not isinstance(location, str):
        return None
    loc = location.strip()
    if not loc.startswith(RELEASE_TAG_PREFIX):
        return None
    tail = loc[len(RELEASE_TAG_PREFIX):]
    if "/" in tail or "?" in tail or "#" in tail:
        return None
    return normalize_semver(tail)


def fetch_latest_release_version(
    *,
    url: str = RELEASE_LATEST_URL,
    timeout: float = HTTP_TIMEOUT_SEC,
) -> tuple[str | None, str | None]:
    """Fetch latest SemVer tag via ``Location`` redirect only (no GitHub REST API, no body parse).

    Returns ``(version_or_none, error_or_none)``.
    """
    headers = {
        "User-Agent": "agent-offload-update-check",
        "Accept": "text/html",
    }
    for method in ("HEAD", "GET"):
        handler = _NoRedirectHandler()
        opener = urllib.request.build_opener(handler)
        req = urllib.request.Request(url, headers=headers, method=method)
        try:
            with opener.open(req, timeout=timeout) as resp:
                loc = handler.location or resp.headers.get("Location") or resp.geturl()
                if loc:
                    loc = urllib.parse.urljoin(url, str(loc))
        except urllib.error.HTTPError as exc:
            try:
                if exc.code == 405 and method == "HEAD":
                    continue
                loc = handler.location
                if not loc and exc.headers:
                    loc = exc.headers.get("Location") or exc.headers.get("location")
                if loc:
                    loc = urllib.parse.urljoin(url, str(loc))
                if not loc:
                    if method == "HEAD":
                        continue
                    return None, f"http_{exc.code}"
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
        except Exception as exc:
            return None, f"network_error:{type(exc).__name__}"

        ver = parse_release_tag_from_location(loc)
        if ver:
            return ver, None
        if method == "HEAD":
            continue
        return None, "invalid_redirect_tag"

    return None, "method_not_allowed"


def refresh_cache(
    *,
    state_dir: str | pathlib.Path | None = None,
    url: str = RELEASE_LATEST_URL,
    timeout: float = HTTP_TIMEOUT_SEC,
    now: float | None = None,
) -> dict[str, Any]:
    """Synchronously probe GitHub latest release redirect and persist result to cache."""
    ts = float(now if now is not None else time.time())
    ver, err = fetch_latest_release_version(url=url, timeout=timeout)
    payload: dict[str, Any] = {
        "schema_version": CACHE_SCHEMA_VERSION,
        "checked_at": round(ts, 3),
        "ok": ver is not None,
        "latest_version": ver,
        "error": err,
    }
    try:
        save_cache(payload, state_dir=state_dir)
    except Exception:
        pass
    return payload


def _is_cache_fresh(cache: dict[str, Any] | None, *, now: float) -> bool:
    if not isinstance(cache, dict):
        return False
    try:
        checked_at = float(cache.get("checked_at") or 0.0)
    except (TypeError, ValueError):
        return False
    if checked_at <= 0:
        return False
    ttl = SUCCESS_TTL_SEC if cache.get("ok") else ERROR_BACKOFF_SEC
    return (now - checked_at) < ttl


def _claim_refresh_debounce_ts(state_dir: pathlib.Path, *, now: float) -> bool:
    """File-locked debounce returning True iff we should spawn a background refresh now."""
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        lock_path = state_dir / LOCK_FILENAME
        stamp_path = state_dir / DEBOUNCE_FILENAME
        with platform_io.file_lock(lock_path, fail_open=True):
            if stamp_path.is_file():
                try:
                    raw = json.loads(stamp_path.read_text(encoding="utf-8"))
                    prev = float(raw.get("ts") or 0.0) if isinstance(raw, dict) else 0.0
                    if (now - prev) < REFRESH_DEBOUNCE_SEC:
                        return False
                except Exception:
                    pass
            _atomic_write_json(stamp_path, {"ts": round(now, 3)})
            return True
    except Exception:
        return False


def _claim_upgrade_debounce_ts(state_dir: pathlib.Path, *, now: float) -> bool:
    """File-locked debounce returning True iff we should spawn a background auto-upgrade now."""
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        lock_path = state_dir / LOCK_FILENAME
        stamp_path = state_dir / UPGRADE_DEBOUNCE_FILENAME
        with platform_io.file_lock(lock_path, fail_open=True):
            if stamp_path.is_file():
                try:
                    raw = json.loads(stamp_path.read_text(encoding="utf-8"))
                    prev = float(raw.get("ts") or 0.0) if isinstance(raw, dict) else 0.0
                    if (now - prev) < UPGRADE_DEBOUNCE_SEC:
                        return False
                except Exception:
                    pass
            _atomic_write_json(stamp_path, {"ts": round(now, 3)})
            return True
    except Exception:
        return False


def _trigger_async_upgrade(
    *,
    target_version: str,
    launch_root: pathlib.Path,
    state_dir: pathlib.Path,
    now: float,
    upg_state: dict[str, Any] | None = None,
    plugins_only: bool = False,
) -> bool:
    """Spawn a detached one-shot ``auto_upgrade.py --apply --background`` child process."""
    norm_ver = normalize_semver(target_version)
    if not norm_ver:
        return False
    if isinstance(upg_state, dict):
        retry_key = "plugins_next_retry_after" if plugins_only else "next_retry_after"
        try:
            next_retry = float(upg_state.get(retry_key) or 0.0)
        except (TypeError, ValueError):
            next_retry = 0.0
        if next_retry > now:
            return False
    auto_script = pathlib.Path(__file__).resolve().parent / "auto_upgrade.py"
    if not auto_script.is_file():
        return False
    if not _claim_upgrade_debounce_ts(state_dir, now=now):
        return False
    try:
        cmd = [
            sys.executable,
            str(auto_script),
            "--apply",
            "--background",
            "--target-version",
            norm_ver,
            "--launch-root",
            str(launch_root),
            "--state-dir",
            str(state_dir),
        ]
        if plugins_only:
            cmd.append("--plugins-only")
        platform_io.spawn_detached_worker(
            cmd,
            cwd=str(state_dir),
            env=os.environ.copy(),
            timeout=5.0,
        )
        return True
    except Exception:
        return False


def _trigger_async_refresh(
    mode: str,
    state_dir: pathlib.Path,
    *,
    now: float,
    launch_root: pathlib.Path | None = None,
    auto_upgrade: bool = False,
    plugins_auto_update: bool = True,
) -> bool:
    root = launch_root if launch_root is not None else DEFAULT_LAUNCH_ROOT
    if mode == "thread":
        key = str(state_dir)
        mono = time.monotonic()
        with _THREAD_LOCK:
            last = _LAST_THREAD_SPAWN.get(key, 0.0)
            if (mono - last) < REFRESH_DEBOUNCE_SEC:
                return False
            _LAST_THREAD_SPAWN[key] = mono

        def _worker() -> None:
            try:
                res = refresh_cache(state_dir=state_dir)
                latest = normalize_semver(str(res.get("latest_version") or ""))
                disk_v = read_disk_plugin_version(root)
                if auto_upgrade and disk_v:
                    if latest and is_newer(latest, disk_v) and not is_version_snoozed(latest):
                        _trigger_async_upgrade(
                            target_version=latest,
                            launch_root=root,
                            state_dir=state_dir,
                            now=time.time(),
                            upg_state=load_upgrade_state(state_dir),
                        )
                    elif plugins_auto_update:
                        _trigger_async_upgrade(
                            target_version=disk_v,
                            launch_root=root,
                            state_dir=state_dir,
                            now=time.time(),
                            upg_state=load_upgrade_state(state_dir),
                            plugins_only=True,
                        )
            except Exception:
                pass

        t = threading.Thread(target=_worker, name="ao-update-check", daemon=True)
        t.start()
        return True

    if mode == "subprocess":
        if not _claim_refresh_debounce_ts(state_dir, now=now):
            return False
        try:
            cmd = [
                sys.executable,
                str(pathlib.Path(__file__).resolve()),
                "--refresh",
                "--state-dir",
                str(state_dir),
                "--launch-root",
                str(root),
            ]
            platform_io.spawn_detached_worker(
                cmd,
                cwd=str(state_dir),
                env=os.environ.copy(),
                timeout=5.0,
            )
            return True
        except Exception:
            return False

    return False


def _upgrade_hint(launch_root: pathlib.Path, *, lang: str = "en") -> str:
    if is_git_checkout(launch_root):
        cmd = f'git -C "{launch_root}" pull --ff-only'
        if lang == "zh":
            return f"执行 `{cmd}` 更新，然后重启宿主/MCP 会话"
        return f"Run `{cmd}`, then restart your host/MCP session"
    if platform_io.is_windows():
        cmd = "irm https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.ps1 | iex"
    else:
        cmd = "curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash"
    if lang == "zh":
        return f"重新运行安装脚本 `{cmd}`，然后重启宿主/MCP 会话"
    return f"Re-run `{cmd}`, then restart your host/MCP session"


def check_update_status(
    *,
    running_version: str | None = None,
    launch_root: str | pathlib.Path | None = None,
    state_dir: str | pathlib.Path | None = None,
    config: dict[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    trigger_async: str | None = None,
    consume_notice: bool = False,
    lang: str = "en",
    now: float | None = None,
) -> dict[str, Any]:
    """Cache-only (<2ms) update, auto-upgrade & restart status check.

    Precedence:
    1. Explicit opt-out (``AGENT_OFFLOAD_NO_UPDATE_CHECK=1`` or ``mode='off'``/``enabled=false``) -> ``disabled``.
    2. Local disk ``plugin.json`` version > ``running_version`` -> ``restart_required`` (highest priority;
       combines with pending auto-upgrade metadata without consuming the one-time notice).
    3. Unnotified ``pending_notice`` matching active ``running_version`` -> ``just_upgraded`` (one-time;
       marked notified when ``consume_notice=True``).
    4. Cached remote ``latest_version`` > ``running_version`` (not snoozed) -> ``update_available``
       (triggers detached ``auto_upgrade.py`` when ``mode='auto'`` and ``trigger_async`` is active).
    5. Otherwise -> ``up_to_date`` (or ``snoozed``).
    """
    ts = float(now if now is not None else time.time())
    root = pathlib.Path(launch_root) if launch_root is not None else DEFAULT_LAUNCH_ROOT
    st_dir = resolve_state_dir(state_dir)
    disk_ver = read_disk_plugin_version(root)
    cur_ver = normalize_semver(running_version) or disk_ver or "0.0.0"

    cfg = _load_config_safe(config)
    mode = resolve_update_mode(config=cfg, env=env)
    plugins_auto = resolve_plugins_auto_update(config=cfg, env=env)

    base: dict[str, Any] = {
        "status": "up_to_date",
        "mode": mode,
        "plugins_auto_update": plugins_auto,
        "running_version": cur_ver,
        "disk_version": disk_ver,
        "latest_version": None,
        "receipt_segment": None,
        "action_hint": "",
        "refresh_triggered": False,
        "upgrade_triggered": False,
        "upgraded_from": None,
        "upgraded_plugins": [],
        "escalation_blocked_plugins": [],
        "changelog_url": None,
        "checked_at": None,
        "remote_disabled": False,
        "last_upgrade": None,
    }

    if mode == "off":
        base["status"] = "disabled"
        base["remote_disabled"] = True
        return base

    upg_state = load_upgrade_state(st_dir)
    if isinstance(upg_state, dict):
        base["last_upgrade"] = {
            "status": upg_state.get("last_status"),
            "reason": upg_state.get("last_reason"),
            "install_mode": upg_state.get("install_mode"),
            "attempt_at": upg_state.get("last_attempt_at"),
        }
    pending = upg_state.get("pending_notice") if isinstance(upg_state, dict) else None
    if not isinstance(pending, dict):
        pending = None

    # 1) Restart required (local disk plugin.json newer than running process; zero network)
    if disk_ver and is_newer(disk_ver, cur_ver):
        base["status"] = "restart_required"
        base["latest_version"] = disk_ver
        if (
            pending
            and not pending.get("notified")
            and normalize_semver(str(pending.get("to_version") or "")) == disk_ver
        ):
            from_v = normalize_semver(str(pending.get("from_version") or "")) or cur_ver
            cl_url = CHANGELOG_TAG_URL_TEMPLATE.format(version=disk_ver)
            base["upgraded_from"] = from_v
            base["changelog_url"] = cl_url
            base["receipt_segment"] = f"↻ Upgraded v{from_v}→v{disk_ver} on disk (restart MCP)"
            if lang == "zh":
                base["action_hint"] = (
                    f"已在后台自动升级到 v{disk_ver}（当前进程仍运行 v{cur_ver}），重启宿主 / MCP Server 后生效。"
                    f"更新日志: {cl_url}"
                )
            else:
                base["action_hint"] = (
                    f"Auto-upgraded to v{disk_ver} on disk (running v{cur_ver}); restart your host / MCP server to activate. "
                    f"Changelog: {cl_url}"
                )
            return base

        base["receipt_segment"] = f"↻ v{disk_ver} on disk (restart MCP)"
        if lang == "zh":
            base["action_hint"] = (
                f"磁盘已更新到 v{disk_ver}（当前运行 v{cur_ver}），请重启宿主 / MCP Server 以加载新版本。"
            )
        else:
            base["action_hint"] = (
                f"v{disk_ver} is installed on disk (running v{cur_ver}); restart your host / MCP server to load it."
            )
        return base

    # 2) One-time post-upgrade notice once the upgraded version (or plugin wave) is active
    if pending and not pending.get("notified"):
        to_v = normalize_semver(str(pending.get("to_version") or ""))
        from_v = normalize_semver(str(pending.get("from_version") or ""))
        raw_plugs = pending.get("plugins")
        plugs: list[dict[str, str]] = []
        if isinstance(raw_plugs, list):
            for p in raw_plugs:
                if isinstance(p, dict) and isinstance(p.get("id"), str):
                    plugs.append({
                        "id": str(p["id"]),
                        "from_version": str(p.get("from_version") or ""),
                        "to_version": str(p.get("to_version") or ""),
                    })
        raw_esc = pending.get("escalations_blocked")
        esc_ids = [
            str(item.get("id") or item)
            for item in (raw_esc if isinstance(raw_esc, list) else [])
            if (isinstance(item, dict) and item.get("id")) or isinstance(item, str)
        ]
        core_upgraded = bool(to_v and from_v and to_v == cur_ver and is_newer(to_v, from_v))
        plugins_only_upgraded = bool(to_v == cur_ver and len(plugs) > 0 and not core_upgraded)

        if core_upgraded or plugins_only_upgraded:
            base["status"] = "just_upgraded"
            base["latest_version"] = to_v
            base["upgraded_plugins"] = plugs
            base["escalation_blocked_plugins"] = esc_ids
            n_plug = len(plugs)
            plug_noun = "plugin" if n_plug == 1 else "plugins"
            plug_list_txt = ", ".join(f"{p['id']}@{p['to_version']}" if p["to_version"] else p["id"] for p in plugs[:4])
            if n_plug > 4:
                plug_list_txt += f" (+{n_plug - 4})"

            if core_upgraded:
                cl_url = CHANGELOG_TAG_URL_TEMPLATE.format(version=to_v)
                base["upgraded_from"] = from_v
                base["changelog_url"] = cl_url
                plug_seg = f" + {n_plug} {plug_noun}" if n_plug > 0 else ""
                base["receipt_segment"] = f"✨ Upgraded v{from_v}→v{to_v}{plug_seg}"
                if lang == "zh":
                    p_note = f"（并同步更新 {n_plug} 个插件：{plug_list_txt}）" if n_plug > 0 else ""
                    base["action_hint"] = f"agent-offload 已自动升级 v{from_v} → v{to_v}{p_note}。更新日志: {cl_url}"
                else:
                    p_note = f" (+ {n_plug} {plug_noun}: {plug_list_txt})" if n_plug > 0 else ""
                    base["action_hint"] = f"agent-offload auto-upgraded v{from_v} → v{to_v}{p_note}. Changelog: {cl_url}"
            else:
                base["upgraded_from"] = cur_ver
                base["receipt_segment"] = f"✨ Upgraded {n_plug} {plug_noun}"
                if lang == "zh":
                    base["action_hint"] = f"已自动更新 {n_plug} 个关联插件：{plug_list_txt}。"
                else:
                    base["action_hint"] = f"Auto-upgraded {n_plug} installed {plug_noun}: {plug_list_txt}."

            if esc_ids:
                esc_txt = ", ".join(esc_ids[:3])
                if lang == "zh":
                    base["action_hint"] += f" 跳过新增权限插件（需终端确认）: {esc_txt}。"
                else:
                    base["action_hint"] += f" Skipped privilege-escalating plugin(s) (run `offload.py plugin update --yes`): {esc_txt}."

            if consume_notice:
                mark_upgrade_notified(to_v, state_dir=st_dir, now=ts)
            return base

    # 3) Remote release check (cache-only on hot path; optional async refresh & auto-upgrade)
    remote_off = is_remote_check_disabled(config=cfg, env=env)
    base["remote_disabled"] = remote_off
    cache = load_cache(st_dir)
    if isinstance(cache, dict):
        base["checked_at"] = cache.get("checked_at")

    if not remote_off and trigger_async in ("thread", "subprocess") and not _is_cache_fresh(cache, now=ts):
        base["refresh_triggered"] = _trigger_async_refresh(
            trigger_async,
            st_dir,
            now=ts,
            launch_root=root,
            auto_upgrade=(mode == "auto"),
            plugins_auto_update=plugins_auto,
        )

    cached_ver = normalize_semver(str(cache.get("latest_version") or "")) if isinstance(cache, dict) else None
    if cached_ver:
        base["latest_version"] = cached_ver
        if is_newer(cached_ver, cur_ver):
            if is_version_snoozed(cached_ver, config=cfg):
                base["status"] = "snoozed"
                return base
            if mode == "auto" and not remote_off and trigger_async in ("thread", "subprocess"):
                base["upgrade_triggered"] = _trigger_async_upgrade(
                    target_version=cached_ver,
                    launch_root=root,
                    state_dir=st_dir,
                    now=ts,
                    upg_state=upg_state,
                )
            base["status"] = "update_available"
            base["receipt_segment"] = f"⬆ v{cached_ver} available"
            hint = _upgrade_hint(root, lang=lang)
            if base["upgrade_triggered"]:
                if lang == "zh":
                    base["action_hint"] = f"发现新版本 v{cached_ver}（当前 v{cur_ver}），已启动后台自动升级。"
                else:
                    base["action_hint"] = f"Update available: v{cached_ver} (current v{cur_ver}); background auto-upgrade started."
            elif lang == "zh":
                base["action_hint"] = f"发现新版本 v{cached_ver}（当前 v{cur_ver}）：{hint}。"
            else:
                base["action_hint"] = f"Update available: v{cached_ver} (current v{cur_ver}). {hint}."
            return base

    return base


def update_config_prefs(
    *,
    enabled: bool | None = None,
    mode: str | None = None,
    plugins_auto_update: bool | None = None,
    snooze_version: str | None = None,
    clear_snooze: bool = False,
    config_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Persist ``update_check`` preferences in user ``config.json`` atomically."""
    norm_mode: str | None = None
    if mode is not None:
        norm_mode = str(mode).strip().lower()
        if norm_mode not in VALID_UPDATE_MODES:
            raise ValueError(
                f"Invalid update_check mode: {mode!r} (expected one of {', '.join(VALID_UPDATE_MODES)})"
            )
        if enabled is not None:
            if (norm_mode == "off" and enabled is True) or (norm_mode != "off" and enabled is False):
                raise ValueError(f"Conflicting update_check preferences: mode={norm_mode!r}, enabled={enabled!r}")

    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    platform_io.ensure_private_dir(cfg_p.parent)
    with platform_io.file_lock(platform_io.config_lock_path(cfg_p)):
        data: dict[str, Any] = {}
        if cfg_p.is_file():
            try:
                loaded = json.loads(cfg_p.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                data = {}
        uc = data.get("update_check")
        if not isinstance(uc, dict):
            uc = {}
            data["update_check"] = uc
        if norm_mode is not None:
            uc["mode"] = norm_mode
            uc["enabled"] = norm_mode != "off"
        elif enabled is not None:
            uc["enabled"] = bool(enabled)
            if not enabled:
                uc["mode"] = "off"
            elif str(uc.get("mode") or "").strip().lower() == "off":
                uc["mode"] = "notify"
        if plugins_auto_update is not None:
            uc["plugins_auto_update"] = bool(plugins_auto_update)
        if clear_snooze:
            uc.pop("snooze_version", None)
            uc.pop("snoozed_versions", None)
        if snooze_version is not None:
            norm = normalize_semver(snooze_version)
            if not norm:
                raise ValueError(f"Invalid SemVer version to snooze: {snooze_version!r} (expected X.Y.Z)")
            uc["snooze_version"] = norm
        _atomic_write_json(cfg_p, data)
    return {"ok": True, "config_path": str(cfg_p), "update_check": dict(uc)}


def format_update_notice_line(status: dict[str, Any], *, lang: str = "en") -> str:
    """Render a concise 1-line human notice for CLI/show/update views (empty when none)."""
    st = status.get("status")
    if st in ("restart_required", "just_upgraded", "update_available"):
        seg = status.get("receipt_segment") or ""
        hint = status.get("action_hint") or ""
        return f"⚡ Update: {seg} — {hint}" if hint else f"⚡ Update: {seg}"
    return ""


def _cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="agent-offload background update-check helper")
    parser.add_argument("--refresh", action="store_true", help="Probe GitHub latest release redirect and update cache")
    parser.add_argument("--state-dir", default=None, help="Override state directory")
    parser.add_argument("--launch-root", default=None, help="Override installation root path")
    parser.add_argument("--timeout", type=float, default=HTTP_TIMEOUT_SEC)
    args = parser.parse_args(argv)
    if args.refresh:
        if is_remote_check_disabled():
            return 0
        res = refresh_cache(state_dir=args.state_dir, timeout=args.timeout)
        latest = normalize_semver(str(res.get("latest_version") or ""))
        root = pathlib.Path(args.launch_root) if args.launch_root else DEFAULT_LAUNCH_ROOT
        st_dir = resolve_state_dir(args.state_dir)
        disk_v = read_disk_plugin_version(root)
        if is_auto_upgrade_enabled() and disk_v:
            if latest and is_newer(latest, disk_v) and not is_version_snoozed(latest):
                _trigger_async_upgrade(
                    target_version=latest,
                    launch_root=root,
                    state_dir=st_dir,
                    now=time.time(),
                    upg_state=load_upgrade_state(st_dir),
                )
            elif resolve_plugins_auto_update():
                _trigger_async_upgrade(
                    target_version=disk_v,
                    launch_root=root,
                    state_dir=st_dir,
                    now=time.time(),
                    upg_state=load_upgrade_state(st_dir),
                    plugins_only=True,
                )
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(_cli_main())
