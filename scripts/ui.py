#!/usr/bin/env python3
"""Zero-dependency on-demand local Web Dashboard for agent-offload (`offload.py ui`, v1.4).

Serves a single self-contained HTML/CSS/JS app over 127.0.0.1 using Python stdlib
`http.server`, backed directly by `~/.local/state/agent-offload/` JSON/JSONL files.
No build step, no resident daemon, no external network calls.
"""

from __future__ import annotations

import html
import http.client
import http.cookies
import http.server
import json
import os
import pathlib
import re
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import audit  # noqa: E402
import backends  # noqa: E402
import budget  # noqa: E402
import jobs  # noqa: E402
import platform_io  # noqa: E402
import role_pool  # noqa: E402
import scenes  # noqa: E402
import update_check  # noqa: E402

ALLOWED_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
DEFAULT_UI_PORT = 8765
DEFAULT_UI_AUTO_START = True
DEFAULT_UI_IDLE_SHUTDOWN_MIN = 0  # 0 = always-on until user stops or turns off
_UI_TOKEN_RE = re.compile(r"^[0-9a-fA-F]{16,128}$")


def _load_ui_version() -> str:
    try:
        meta = json.loads((pathlib.Path(__file__).resolve().parent.parent / "plugin.json").read_text(encoding="utf-8"))
        ver = str(meta.get("version") or "").strip()
        if ver:
            return ver
    except Exception:
        pass
    return "1.11.0"


_UI_VERSION = _load_ui_version()
LAUNCH_ROOT = pathlib.Path(__file__).resolve().parent.parent
try:
    RUNNING_VERSION = update_check.read_disk_plugin_version(LAUNCH_ROOT) or _UI_VERSION
except Exception:
    RUNNING_VERSION = _UI_VERSION
SESSION_COOKIE_NAME = "offload_session"
_TURN_LINE_RE = re.compile(r"T(\d+)[^\d]*?([\d.]+)\s*(ms|s)", re.IGNORECASE)


def _atomic_write_text(path: pathlib.Path, content: str, *, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    tmp.write_text(content, encoding="utf-8")
    if private and os.name == "posix":
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    platform_io.atomic_replace(tmp, path)


def _is_test_env() -> bool:
    """Skip automatic background UI spawning during unit tests unless explicitly forced."""
    if os.environ.get("AGENT_OFFLOAD_NO_UI_AUTOSTART", "").strip().lower() in ("1", "true", "yes"):
        return True
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    if "unittest" in sys.modules:
        return True
    return False


def get_ui_prefs(config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read local dashboard preferences from user config (default: auto_start=True, always-on)."""
    cfg = config if isinstance(config, dict) else backends.load_user_config()
    raw = cfg.get("ui") if isinstance(cfg, dict) else None
    ui_cfg = raw if isinstance(raw, dict) else {}
    auto_start = ui_cfg.get("auto_start")
    if not isinstance(auto_start, bool):
        auto_start = DEFAULT_UI_AUTO_START
    idle_min = ui_cfg.get("idle_shutdown_min")
    try:
        idle_val = int(idle_min) if idle_min is not None and not isinstance(idle_min, bool) else DEFAULT_UI_IDLE_SHUTDOWN_MIN
    except (TypeError, ValueError):
        idle_val = DEFAULT_UI_IDLE_SHUTDOWN_MIN
    idle_val = max(0, min(1440, idle_val))
    port_raw = ui_cfg.get("port")
    try:
        port_val = int(port_raw) if port_raw is not None and not isinstance(port_raw, bool) else DEFAULT_UI_PORT
    except (TypeError, ValueError):
        port_val = DEFAULT_UI_PORT
    if not (1024 <= port_val <= 65535):
        port_val = DEFAULT_UI_PORT
    return {
        "auto_start": auto_start,
        "idle_shutdown_min": idle_val,
        "port": port_val,
        "host": "127.0.0.1",
    }


def update_ui_prefs(
    *,
    auto_start: bool | None = None,
    idle_shutdown_min: int | None = None,
    port: int | None = None,
    config_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Atomically persist `ui` preferences in user config.json."""
    if auto_start is not None and not isinstance(auto_start, bool):
        raise ValueError("auto_start must be a boolean")
    if idle_shutdown_min is not None:
        if isinstance(idle_shutdown_min, bool) or not isinstance(idle_shutdown_min, int):
            raise ValueError("idle_shutdown_min must be an integer (0..1440)")
        if not (0 <= idle_shutdown_min <= 1440):
            raise ValueError("idle_shutdown_min must be between 0 and 1440")
    if port is not None:
        if isinstance(port, bool) or not isinstance(port, int) or not (1024 <= port <= 65535):
            raise ValueError("port must be an integer between 1024 and 65535")

    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    data: dict[str, Any] = {}
    if cfg_p.is_file():
        try:
            loaded = json.loads(cfg_p.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}
    ui_sec = data.get("ui")
    if not isinstance(ui_sec, dict):
        ui_sec = {}
        data["ui"] = ui_sec
    if auto_start is not None:
        ui_sec["auto_start"] = auto_start
    if idle_shutdown_min is not None:
        ui_sec["idle_shutdown_min"] = idle_shutdown_min
    if port is not None:
        ui_sec["port"] = port
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(cfg_p, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return {"ok": True, "ui": get_ui_prefs(data), "config_path": str(cfg_p)}


def _ui_daemon_path(state_dir: pathlib.Path | None = None) -> pathlib.Path:
    import job_store

    return (state_dir or job_store.STATE_DIR) / "ui_daemon.json"


def _ui_token_path(state_dir: pathlib.Path | None = None) -> pathlib.Path:
    import job_store

    return (state_dir or job_store.STATE_DIR) / "ui_token"


def _get_or_create_persistent_token(state_dir: pathlib.Path | None = None) -> str:
    """Reuse a 0600-protected per-machine token so browser tabs survive restarts without 403."""
    tpath = _ui_token_path(state_dir)
    try:
        if tpath.is_file():
            existing = tpath.read_text(encoding="utf-8").strip()
            if _UI_TOKEN_RE.match(existing):
                return existing
    except Exception:
        pass
    tok = secrets.token_hex(16)
    try:
        _atomic_write_text(tpath, tok + "\n", private=True)
    except Exception:
        pass
    return tok


def _write_daemon_state(
    state_dir: pathlib.Path | None,
    *,
    pid: int,
    host: str,
    port: int,
    token: str,
) -> pathlib.Path:
    dpath = _ui_daemon_path(state_dir)
    display_host = f"[{host}]" if ":" in str(host) else str(host)
    payload = {
        "pid": int(pid),
        "host": str(host),
        "port": int(port),
        "token": str(token),
        "url": f"http://{display_host}:{int(port)}/?token={token}",
        "version": RUNNING_VERSION,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    _atomic_write_text(dpath, json.dumps(payload, ensure_ascii=False, indent=2) + "\n", private=True)
    return dpath


def _clear_daemon_state_if_owned(state_dir: pathlib.Path | None, pid: int) -> None:
    dpath = _ui_daemon_path(state_dir)
    try:
        if not dpath.is_file():
            return
        cur = _safe_read_json(dpath)
        if not cur or int(cur.get("pid") or 0) == int(pid):
            dpath.unlink(missing_ok=True)
    except Exception:
        pass


def _http_health_check(host: str, port: int, token: str, timeout: float = 0.45) -> dict[str, Any] | None:
    conn = None
    try:
        conn = http.client.HTTPConnection(str(host), int(port), timeout=timeout)
        conn.request("GET", "/api/health", headers={"X-Offload-Token": str(token)})
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        if resp.status != 200:
            return None
        data = json.loads(raw)
        if isinstance(data, dict) and data.get("ok") is True:
            return data
    except Exception:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return None


def _pick_available_port(host: str, preferred_port: int, max_offset: int = 10) -> int:
    if preferred_port == 0:
        return 0
    for offset in range(max_offset + 1):
        cand = preferred_port + offset
        if cand > 65535:
            break
        with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, cand))
                return cand
            except OSError:
                continue
    return preferred_port


def probe_dashboard_daemon(*, state_dir: pathlib.Path | None = None, timeout: float = 0.45) -> dict[str, Any]:
    """Check whether the single-instance local dashboard daemon is alive and healthy."""
    dpath = _ui_daemon_path(state_dir)
    info = _safe_read_json(dpath)
    if not info:
        return {"running": False, "state_path": str(dpath)}
    pid = int(info.get("pid") or 0)
    host = str(info.get("host") or "127.0.0.1")
    port = int(info.get("port") or 0)
    token = str(info.get("token") or "")
    if pid <= 0 or port <= 0 or not token:
        try:
            dpath.unlink(missing_ok=True)
        except Exception:
            pass
        return {"running": False, "state_path": str(dpath)}
    if not platform_io.pid_alive(pid):
        try:
            dpath.unlink(missing_ok=True)
        except Exception:
            pass
        return {"running": False, "state_path": str(dpath)}
    health = _http_health_check(host, port, token, timeout=timeout)
    if not health:
        return {"running": False, "pid": pid, "port": port, "unresponsive": True, "state_path": str(dpath)}
    display_host = f"[{host}]" if ":" in host else host
    ver = str(health.get("version") or info.get("version") or "")
    return {
        "running": True,
        "pid": int(health.get("pid") or pid),
        "host": host,
        "port": int(health.get("port") or port),
        "token": token,
        "url": f"http://{display_host}:{int(health.get('port') or port)}/?token={token}",
        "version": ver,
        "stale": bool(ver and ver != RUNNING_VERSION),
        "started_at": info.get("started_at"),
        "state_path": str(dpath),
    }


def stop_dashboard_daemon(*, state_dir: pathlib.Path | None = None, timeout: float = 2.5) -> dict[str, Any]:
    """Gracefully stop the running single-instance dashboard daemon."""
    dpath = _ui_daemon_path(state_dir)
    info = _safe_read_json(dpath)
    if not info:
        return {"ok": True, "stopped": False, "was_running": False}
    pid = int(info.get("pid") or 0)
    host = str(info.get("host") or "127.0.0.1")
    port = int(info.get("port") or 0)
    token = str(info.get("token") or "")
    was_alive = pid > 0 and platform_io.pid_alive(pid)
    if was_alive and port > 0 and token:
        conn = None
        try:
            conn = http.client.HTTPConnection(host, port, timeout=0.8)
            conn.request(
                "POST",
                "/api/ui/stop",
                body=b"{}",
                headers={"X-Offload-Token": token, "Content-Type": "application/json", "Content-Length": "2"},
            )
            conn.getresponse().read()
        except Exception:
            pass
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    deadline = time.monotonic() + max(0.3, timeout)
    while was_alive and time.monotonic() < deadline:
        if not platform_io.pid_alive(pid):
            break
        time.sleep(0.08)
    if was_alive and platform_io.pid_alive(pid):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        t2 = time.monotonic() + 1.0
        while time.monotonic() < t2 and platform_io.pid_alive(pid):
            time.sleep(0.08)
    try:
        dpath.unlink(missing_ok=True)
    except Exception:
        pass
    return {"ok": True, "stopped": was_alive, "was_running": was_alive, "pid": pid or None}


def ensure_dashboard_running(
    *,
    host: str = "127.0.0.1",
    port: int | None = None,
    cwd: str | None = None,
    state_dir: pathlib.Path | None = None,
    config: dict[str, Any] | None = None,
    force: bool = False,
    wait_ready: bool = True,
) -> dict[str, Any]:
    """Ensure exactly one detached local dashboard daemon is running (never spawns duplicates)."""
    if host not in ALLOWED_LOOPBACK_HOSTS:
        raise ValueError(f"Dashboard host must be loopback ({sorted(ALLOWED_LOOPBACK_HOSTS)}), got {host!r}")
    prefs = get_ui_prefs(config)
    if not force:
        if _is_test_env() or not prefs["auto_start"]:
            st = probe_dashboard_daemon(state_dir=state_dir)
            st["auto_start"] = prefs["auto_start"]
            st["skipped"] = True
            return st

    import job_store

    sdir = state_dir or job_store.STATE_DIR
    sdir.mkdir(parents=True, exist_ok=True)
    lock_path = sdir / "ui_daemon.lock"
    with platform_io.file_lock(lock_path):
        st = probe_dashboard_daemon(state_dir=sdir)
        if st.get("running"):
            st["reused"] = True
            st["auto_start"] = prefs["auto_start"]
            return st

        target_port = int(port) if port is not None else int(prefs["port"])
        bound_port = _pick_available_port(host, target_port)
        offload_py = pathlib.Path(__file__).resolve().parent / "offload.py"
        cmd = [
            sys.executable,
            str(offload_py),
            "ui",
            "start",
            "--foreground",
            "--no-open",
            "--daemon-child",
            "--host",
            str(host),
            "--port",
            str(bound_port),
        ]
        if cwd:
            cmd.extend(["--cwd", str(cwd)])
        env = os.environ.copy()
        if state_dir is not None:
            env["AGENT_OFFLOAD_STATE_DIR"] = str(sdir)
        popen_kw: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "env": env,
            "close_fds": True,
        }
        if os.name == "posix":
            popen_kw["start_new_session"] = True
        elif hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
            popen_kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "DETACHED_PROCESS", 0)
        proc = subprocess.Popen(cmd, **popen_kw)

        if not wait_ready:
            return {
                "running": True,
                "starting": True,
                "pid": proc.pid,
                "host": host,
                "port": bound_port,
                "auto_start": prefs["auto_start"],
            }

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            cur = probe_dashboard_daemon(state_dir=sdir, timeout=0.35)
            if cur.get("running"):
                cur["reused"] = False
                cur["auto_start"] = prefs["auto_start"]
                return cur
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        return {
            "running": False,
            "pid": proc.pid,
            "host": host,
            "port": bound_port,
            "error": "daemon_start_timeout",
            "auto_start": prefs["auto_start"],
        }


def maybe_autostart_dashboard(*, cwd: str | None = None, config: dict[str, Any] | None = None) -> None:
    """Fast, non-blocking fire-and-forget autostart for CLI & MCP entrypoints."""
    try:
        if _is_test_env():
            return
        prefs = get_ui_prefs(config)
        if not prefs["auto_start"]:
            return
        # Fast path: skip locking/spawning if PID in ui_daemon.json is already alive
        info = _safe_read_json(_ui_daemon_path())
        pid = int(info.get("pid") or 0) if info else 0
        if pid > 0 and platform_io.pid_alive(pid):
            return
        ensure_dashboard_running(cwd=cwd, config=config, force=False, wait_ready=False)
    except Exception:
        return


def _safe_read_json(path: pathlib.Path) -> dict[str, Any]:
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def _read_audit_events(audit_path: pathlib.Path) -> list[dict[str, Any]]:
    if not audit_path.exists():
        return []
    out: list[dict[str, Any]] = []
    try:
        for line in audit_path.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                ev = json.loads(s)
                if isinstance(ev, dict):
                    out.append(ev)
            except ValueError:
                continue
    except OSError:
        return []
    return out


def _list_trace_files(log_dir: pathlib.Path, limit: int = 80) -> list[dict[str, Any]]:
    if not log_dir.exists() or not log_dir.is_dir():
        return []
    files = sorted(
        (p for p in log_dir.glob("*-trace-*.md") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]
    out: list[dict[str, Any]] = []
    for p in files:
        try:
            st = p.stat()
            out.append({"name": p.name, "size": st.st_size, "mtime": st.st_mtime})
        except OSError:
            continue
    return out


def _read_trace_safe(log_dir: pathlib.Path, name: str) -> dict[str, Any] | None:
    """Safely read a trace/log file strictly inside log_dir (blocks path traversal)."""
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    base = log_dir.resolve()
    target = (base / name).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    if not target.is_file():
        return None
    content = target.read_text(encoding="utf-8", errors="replace")
    # Collapse repeated tool lines for the same turn; keep max duration, sort by index.
    best_ms: dict[int, int] = {}
    for m in _TURN_LINE_RE.finditer(content):
        t_idx = int(m.group(1))
        val = float(m.group(2))
        unit = m.group(3).lower()
        ms = int(val if unit == "ms" else val * 1000)
        prev = best_ms.get(t_idx)
        if prev is None or ms > prev:
            best_ms[t_idx] = ms
    turns = [{"turn": f"T{idx}", "ms": best_ms[idx]} for idx in sorted(best_ms)]
    return {
        "name": target.name,
        "size": target.stat().st_size,
        "content": content[:60_000],
        "truncated": len(content) > 60_000,
        "turn_bars": turns[:40],
    }


def _mcp_snippets() -> dict[str, str]:
    """Single source of truth for MCP/hook config snippets (delegates to backends.generate_mcp_snippets)."""
    import job_store

    all_sn = backends.generate_mcp_snippets(job_store.PLUGIN_ROOT)
    return {
        "antigravity": all_sn["antigravity"],
        "claude_code": all_sn["claude_code"],
        "codex": all_sn["codex"],
        "claude_code_hook": all_sn["claude_code_hook"],
        "cursor": all_sn["cursor"],
        "cursor_hook": all_sn["cursor_hook"],
    }


def _cache_hit_pct(event: dict[str, Any]) -> float:
    """KV cache hit %: cache_read / (input + cache_read + cache_write), clamped to [0, 100]."""
    wt = event.get("worker_tokens")
    if not isinstance(wt, dict):
        wt = {}

    def _num(key: str) -> float:
        try:
            return float(wt.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0

    denom = _num("input") + _num("cache_read") + _num("cache_write")
    pct = round(_num("cache_read") / denom * 100.0, 1) if denom > 0 else 0.0
    if pct < 0.0:
        return 0.0
    if pct > 100.0:
        return 100.0
    return pct


def _collect_plugins_snapshot(
    *,
    config_dir: pathlib.Path | None = None,
    state_root: pathlib.Path | None = None,
    scores_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Collect local-only plugin inventory, SHA-256 health & empirical scores (zero network calls)."""
    import plugin_registry as _pr

    dump = _pr.dump_plugins(config_dir=config_dir, state_root=state_root)
    listed = {
        row["id"]: row
        for row in _pr.list_plugins(config_dir=config_dir, state_root=state_root)
    }
    score_by_prefix: dict[str, dict[str, Any]] = {}
    for row in scores_rows or []:
        tk = str(row.get("target_key") or "")
        if tk.startswith("plugin:"):
            prefix = tk.split("/", 1)[0]
            if prefix not in score_by_prefix:
                score_by_prefix[prefix] = {
                    "target_key": tk,
                    "score": row.get("score"),
                    "n_eff": row.get("n_eff"),
                    "bucket": row.get("bucket"),
                }

    plugins: list[dict[str, Any]] = []
    for item in dump.get("plugins") or []:
        pid = str(item.get("id") or "")
        meta = listed.get(pid, {})
        enc = _pr.encode_plugin_id(pid) if _pr.validate_plugin_id(pid) else ""
        origin = str(item.get("origin") or "external")
        cli_manage = f"offload.py plugin {'on' if origin == 'builtin' else 'add'} {pid}"
        cli_remove = "" if origin == "builtin" else f"offload.py plugin rm {pid}"
        plugins.append({
            "id": pid,
            "origin": origin,
            "kind": item.get("kind") or meta.get("kind") or "-",
            "subtype": meta.get("subtype") or "-",
            "version": item.get("version") or meta.get("version") or "-",
            "enabled": bool(item.get("enabled", True)),
            "health": str(item.get("health") or "ready"),
            "health_detail": item.get("health_detail"),
            "trust_tier": item.get("trust_tier") or meta.get("trust_tier") or "read",
            "billing_hint": meta.get("billing_hint") or "local-free",
            "transport_type": item.get("transport_type") or (meta.get("transport") or {}).get("type") or "declarative",
            "tree_sha256": item.get("tree_sha256"),
            "install_path": item.get("install_path"),
            "permissions": item.get("permissions") or {},
            "name": meta.get("name") or {"en": pid},
            "summary": meta.get("summary") or {"en": ""},
            "local_score": score_by_prefix.get(f"plugin:{enc}") if enc else None,
            "cli_manage_cmd": cli_manage,
            "cli_remove_cmd": cli_remove,
        })

    reg_cache = dump.get("registry_cache") or {"exists": False, "entry_count": 0}
    if not reg_cache.get("exists"):
        bundled_idx = pathlib.Path(__file__).resolve().parent.parent / "registry" / "dist" / "index.json"
        try:
            if bundled_idx.is_file():
                raw_idx = json.loads(bundled_idx.read_text(encoding="utf-8"))
                if isinstance(raw_idx, dict) and isinstance(raw_idx.get("plugins"), list):
                    reg_cache = {
                        "exists": True,
                        "source": "bundled",
                        "fetched_at": str(raw_idx.get("generated_at") or "bundled"),
                        "entry_count": len(raw_idx["plugins"]),
                    }
        except (OSError, ValueError):
            pass

    return {
        "preset": dump.get("preset", "essentials"),
        "config_dir": dump.get("config_dir"),
        "lockfile": dump.get("lockfile"),
        "precedence": dump.get("precedence") or [],
        "registry_cache": reg_cache,
        "marketplace_url": "https://agentoffload.dev/plugins/",
        "plugins": plugins,
    }


def _derive_state_root(state_dir: pathlib.Path | None) -> pathlib.Path | None:
    if state_dir is None:
        return None
    return state_dir.parent if state_dir.name == "state" else state_dir


def _load_config_at(config_path: str | pathlib.Path | None = None) -> dict[str, Any]:
    """Read user config.json from an explicit path (test isolation) or default XDG path."""
    if config_path is None:
        return backends.load_user_config()
    cfg_p = pathlib.Path(config_path)
    if not cfg_p.is_file():
        return {}
    try:
        loaded = json.loads(cfg_p.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def _save_config_at(cfg: dict[str, Any], config_path: str | pathlib.Path | None = None) -> pathlib.Path:
    """Atomically persist config.json (0600) to explicit path or default user config."""
    if config_path is None:
        return backends.save_user_config(cfg)
    cfg_p = pathlib.Path(config_path)
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(cfg_p, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", private=True)
    return cfg_p


def _effective_forbidden_models(cfg: dict[str, Any]) -> tuple[str, ...]:
    """Combine built-in/env forbidden rules with cfg.forbidden_models."""
    base = list(backends.get_forbidden_models())
    extra = [
        str(x).strip().lower()
        for x in (cfg.get("forbidden_models") or [])
        if isinstance(x, str) and x.strip()
    ]
    seen: set[str] = set()
    merged: list[str] = []
    for item in base + extra:
        if item and item not in seen:
            seen.add(item)
            merged.append(item)
    return tuple(merged)


def _read_feedback_applied(state_dir: pathlib.Path) -> dict[str, list[str]]:
    """Read already-recorded `<run_id>:<up|down>` feedback tags from routing_scores.json."""
    import routing_scores as _rs

    raw = _safe_read_json(_rs.scores_path(state_dir))
    applied = raw.get("applied_feedback")
    out: dict[str, list[str]] = {}
    if not isinstance(applied, list):
        return out
    for entry in applied:
        text = str(entry or "")
        if ":" not in text:
            continue
        rid, _, direction = text.rpartition(":")
        if rid and direction in ("up", "down"):
            bucket = out.setdefault(rid, [])
            if direction not in bucket:
                bucket.append(direction)
    for dirs in out.values():
        dirs.sort()
    return out


def _compute_breakdowns(windowed_events: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Aggregate per-model and per-repo performance/savings rows over windowed run events."""
    import routing_scores as _rs

    by_model: dict[str, dict[str, Any]] = {}
    by_repo: dict[str, dict[str, Any]] = {}
    for ev in windowed_events:
        if not isinstance(ev, dict):
            continue
        if str(ev.get("event") or "run") != "run":
            continue
        backend = str(ev.get("backend") or "unknown")
        model = str(ev.get("model") or "unknown")
        mkey = f"{backend}/{model}"
        tk = _rs.make_target_key(backend, model, group_id=ev.get("group_id"))
        outcome = str(ev.get("outcome") or "")
        ok_inc = 1 if outcome == "ok" else 0
        fail_inc = 1 if outcome in ("failed", "timeout", "guardrail_blocked", "read_only_violation", "stall_detected") else 0
        shielded = int(ev.get("shielded_tokens") or 0)
        cost = float(ev.get("worker_cost_usd") or 0.0)
        wasted = float(ev.get("wasted_usd") or 0.0)
        dur = float(ev.get("duration_ms") or 0.0)
        wt = ev.get("worker_tokens") or {}
        t_in = int(wt.get("input") or 0) if isinstance(wt, dict) else 0
        t_cr = int(wt.get("cache_read") or 0) if isinstance(wt, dict) else 0
        t_cw = int(wt.get("cache_write") or 0) if isinstance(wt, dict) else 0

        m = by_model.setdefault(
            mkey,
            {
                "key": mkey,
                "backend": backend,
                "model": model,
                "target_key": tk,
                "runs": 0,
                "ok": 0,
                "failed": 0,
                "shielded_tokens": 0,
                "worker_cost_usd": 0.0,
                "wasted_usd": 0.0,
                "_dur_sum": 0.0,
                "_cr_sum": 0,
                "_denom_sum": 0,
            },
        )
        m["runs"] += 1
        m["ok"] += ok_inc
        m["failed"] += fail_inc
        m["shielded_tokens"] += shielded
        m["worker_cost_usd"] += cost
        m["wasted_usd"] += wasted
        m["_dur_sum"] += dur
        m["_cr_sum"] += t_cr
        m["_denom_sum"] += t_in + t_cr + t_cw

        repo = str(ev.get("cwd_name") or "unknown")
        r = by_repo.setdefault(
            repo,
            {
                "repo": repo,
                "runs": 0,
                "ok": 0,
                "failed": 0,
                "shielded_tokens": 0,
                "worker_cost_usd": 0.0,
                "wasted_usd": 0.0,
                "_dur_sum": 0.0,
            },
        )
        r["runs"] += 1
        r["ok"] += ok_inc
        r["failed"] += fail_inc
        r["shielded_tokens"] += shielded
        r["worker_cost_usd"] += cost
        r["wasted_usd"] += wasted
        r["_dur_sum"] += dur

    model_rows: list[dict[str, Any]] = []
    for row in by_model.values():
        runs = max(1, int(row["runs"]))
        denom = int(row.pop("_denom_sum"))
        cr = int(row.pop("_cr_sum"))
        dur_sum = float(row.pop("_dur_sum"))
        row["worker_cost_usd"] = round(float(row["worker_cost_usd"]), 6)
        row["wasted_usd"] = round(float(row["wasted_usd"]), 6)
        row["avg_duration_ms"] = round(dur_sum / runs, 1)
        row["cache_hit_pct"] = round((cr / denom) * 100.0, 1) if denom > 0 else None
        model_rows.append(row)
    model_rows.sort(key=lambda x: (-x["runs"], -x["shielded_tokens"], x["key"]))

    repo_rows: list[dict[str, Any]] = []
    for row in by_repo.values():
        runs = max(1, int(row["runs"]))
        dur_sum = float(row.pop("_dur_sum"))
        row["worker_cost_usd"] = round(float(row["worker_cost_usd"]), 6)
        row["wasted_usd"] = round(float(row["wasted_usd"]), 6)
        row["avg_duration_ms"] = round(dur_sum / runs, 1)
        repo_rows.append(row)
    repo_rows.sort(key=lambda x: (-x["runs"], -x["shielded_tokens"], x["repo"]))

    return {"by_model": model_rows[:30], "by_repo": repo_rows[:30]}


def _collect_available_candidates(
    cfg: dict[str, Any],
    discovered: list[dict[str, Any]],
    pools: dict[str, list[dict[str, Any]]],
) -> list[str]:
    """Build instant, deduplicated, flagship-filtered candidate identifiers for UI pool pickers."""
    forbidden = _effective_forbidden_models(cfg)
    raw: list[str] = []
    for gid in sorted(role_pool.get_route_groups(cfg).keys()):
        raw.append(f"group:{gid}")
    for role_items in pools.values():
        for entry in role_items:
            if entry.get("kind") == "route_group" and entry.get("group_id"):
                raw.append(f"group:{entry['group_id']}")
            elif entry.get("backend") and entry.get("model"):
                raw.append(f"{entry['backend']}:{entry['model']}")
    for b in discovered:
        bname = str(b.get("name") or "").strip()
        if not bname:
            continue
        for k in ("default_worker_model", "default_fast_model"):
            m = str(b.get(k) or "").strip()
            if m:
                raw.append(f"{bname}:{m}")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if item in seen:
            continue
        safe, skipped = role_pool.filter_safe_pool_entries([item], forbidden=forbidden, user_config=cfg)
        if safe and not skipped:
            seen.add(item)
            out.append(item)
    return out


def submit_ui_feedback(
    run_id: str,
    direction: str,
    *,
    target_key: str | None = None,
    scene: str | None = None,
    gray: bool | None = None,
    state_dir: pathlib.Path | None = None,
    config_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Record explicit 👍/👎 user feedback from the local Web UI."""
    import job_store
    import routing_scores as _rs

    rid = str(run_id or "").strip()
    if not rid:
        raise ValueError("run_id is required")
    norm_dir = str(direction or "").strip().lower()
    if norm_dir not in ("up", "down"):
        raise ValueError("direction must be 'up' or 'down'")

    sdir = state_dir or job_store.STATE_DIR
    tk = str(target_key or "").strip()
    sc = str(scene or "").strip()
    is_gray = bool(gray) if gray is not None else False
    if not tk or not sc:
        audit_path = audit.resolve_audit_path(sdir)
        raw_events, _skipped = audit.read_audit_events(audit_path)
        for ev in reversed(raw_events):
            if str(ev.get("run_id") or "").strip() == rid:
                if not tk:
                    tk = _rs.make_target_key(
                        str(ev.get("backend") or ""),
                        str(ev.get("model") or ""),
                        group_id=ev.get("group_id"),
                    )
                if not sc:
                    sc = str(ev.get("scene") or "research").strip()
                if gray is None:
                    is_gray = bool(ev.get("is_gray", False))
                break
    if not tk or not sc:
        raise ValueError("run_id_not_found")
    cfg = _load_config_at(config_path)
    return _rs.record_feedback(
        rid,
        tk,
        sc,
        norm_dir,
        source="user",
        gray=is_gray,
        state_dir=sdir,
        user_config=cfg,
    )


def update_role_pool_from_ui(
    role: str,
    candidates: list[str],
    *,
    config_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Fail-closed update/reorder of a single role pool from the local Web UI."""
    norm_role = str(role or "").strip()
    if norm_role not in ("worker", "fast", "review_pool"):
        raise ValueError("role must be 'worker', 'fast', or 'review_pool'")
    if not isinstance(candidates, list):
        raise ValueError("candidates must be a list of strings")
    if len(candidates) > 12:
        raise ValueError("candidates cannot exceed 12 entries")

    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in candidates:
        if not isinstance(raw, str):
            raise ValueError("Every candidate must be a string")
        item = raw.strip()
        if not item or len(item) > 160:
            raise ValueError("Candidate must be a non-empty string (<= 160 chars)")
        if item not in seen:
            seen.add(item)
            cleaned.append(item)

    if norm_role in ("worker", "fast") and not cleaned:
        raise ValueError(f"{norm_role} pool cannot be empty")

    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    with platform_io.file_lock(cfg_p.with_suffix(".lock")):
        cfg = _load_config_at(config_path)
        forbidden = _effective_forbidden_models(cfg)
        rgs = role_pool.get_route_groups(cfg)
        known_backends = set(backends.KNOWN_BACKENDS)

        # Preserve existing billing tags when reordering existing entries.
        existing_billing: dict[tuple[str, str], str] = {}
        for prev in role_pool.get_role_pool(norm_role, cfg, forbidden=forbidden):
            if prev.get("kind") != "route_group" and prev.get("billing"):
                existing_billing[(str(prev["backend"]), str(prev["model"]))] = str(prev["billing"])

        stored: list[Any] = []
        resolved_entries: list[dict[str, Any]] = []
        for item in cleaned:
            if item.startswith("group:"):
                gid = item[len("group:") :].strip()
                if not gid or gid not in rgs:
                    raise ValueError(f"Unknown route group: {item}")
                parsed = role_pool.parse_pool_spec([item], user_config=cfg)
                safe, skipped = role_pool.filter_safe_pool_entries(parsed, forbidden=forbidden, user_config=cfg)
                if not safe or skipped:
                    raise ValueError(f"Forbidden or blocked route group: {item}")
                stored.append(f"group:{gid}")
                resolved_entries.append(safe[0])
            else:
                if ":" not in item:
                    raise ValueError(f"Invalid candidate format (expected backend:model or group:<id>): {item}")
                bname, _, model = item.partition(":")
                bname = bname.strip()
                model = model.strip()
                if not bname or not model:
                    raise ValueError(f"Invalid candidate: {item}")
                if bname not in known_backends and not bname.startswith("plugin:"):
                    raise ValueError(f"Unknown backend: {bname}")
                hit, _rule = backends.is_forbidden_model(model, forbidden)
                if hit:
                    raise ValueError(f"Forbidden flagship model: {model}")
                ent_dict: dict[str, Any] = {"backend": bname, "model": model}
                prev_bill = existing_billing.get((bname, model))
                if prev_bill:
                    ent_dict["billing"] = prev_bill
                safe, skipped = role_pool.filter_safe_pool_entries([ent_dict], forbidden=forbidden, user_config=cfg)
                if not safe or skipped:
                    raise ValueError(f"Forbidden or invalid candidate: {item}")
                stored.append(ent_dict)
                resolved_entries.append(safe[0])

        rp_sec = dict(cfg.get("role_pool") or {}) if isinstance(cfg.get("role_pool"), dict) else {}
        rp_sec[norm_role] = stored
        cfg["role_pool"] = rp_sec

        if norm_role in ("worker", "fast") and resolved_entries:
            primary = resolved_entries[0]
            pb = str(primary["backend"])
            pm = str(primary["model"])
            tier_key = "worker_model" if norm_role == "worker" else "fast_model"
            b_sec = dict(cfg.get("backends") or {}) if isinstance(cfg.get("backends"), dict) else {}
            cur = dict(b_sec.get(pb) or {}) if isinstance(b_sec.get(pb), dict) else {}
            cur[tier_key] = pm
            b_sec[pb] = cur
            cfg["backends"] = b_sec
            if norm_role == "worker" and not str(cfg.get("default_backend") or "").strip():
                cfg["default_backend"] = pb

        _save_config_at(cfg, config_path)
        return {"ok": True, "role": norm_role, "pool": role_pool.get_role_pool(norm_role, cfg, forbidden=forbidden)}


def run_ui_smoke_probe(
    target: str,
    *,
    timeout: int = 12,
    config_path: str | pathlib.Path | None = None,
    smoke_probe_fn: Any = None,
) -> dict[str, Any]:
    """Run a bounded read-only smoke probe on a cheap model candidate or route group."""
    import setup_wizard as _sw

    raw = str(target or "").strip()
    if not raw or len(raw) > 160:
        raise ValueError("target is required")
    cfg = _load_config_at(config_path)
    forbidden = _effective_forbidden_models(cfg)

    if raw.startswith("group:"):
        gid = raw[len("group:") :].strip()
        rgs = role_pool.get_route_groups(cfg)
        gdef = rgs.get(gid)
        if not gdef:
            raise ValueError(f"Unknown route group: {raw}")
        if gdef.get("may_route_to_flagship") is True and not gdef.get("allow_flagship_route_group"):
            raise ValueError(f"Blocked flagship route group: {raw}")
        bname = str(gdef["backend"])
        model = str(gdef["model"])
    else:
        if ":" not in raw:
            raise ValueError("target must be 'backend:model' or 'group:<id>'")
        bname, _, model = raw.partition(":")
        bname = bname.strip()
        model = model.strip()
        if not bname or not model:
            raise ValueError("target must include both backend and model")

    if bname not in set(backends.KNOWN_BACKENDS):
        raise ValueError(f"Unsupported backend for smoke probe: {bname}")
    hit, _rule = backends.is_forbidden_model(model, forbidden)
    if hit:
        raise ValueError(f"Forbidden flagship model: {model}")

    try:
        t_sec = 12 if isinstance(timeout, bool) else min(max(int(timeout), 2), 20)
    except (TypeError, ValueError):
        t_sec = 12
    probe_fn = smoke_probe_fn or _sw._run_smoke_probe
    res = probe_fn(bname, model, timeout=t_sec)
    return {
        "ok": bool(res.get("ok")),
        "target": raw,
        "backend": bname,
        "model": str(res.get("model") or model),
        "duration_ms": res.get("duration_ms"),
        "reply": str(res.get("reply") or ""),
        "error": str(res.get("error") or ""),
    }


def discover_safe_pool_candidates(
    *,
    timeout: int = 8,
    config_path: str | pathlib.Path | None = None,
    scan_all_backends_fn: Any = None,
) -> dict[str, Any]:
    """Scan installed backends and return flagship-filtered safe candidates for pool binding."""
    cfg = _load_config_at(config_path)
    forbidden = _effective_forbidden_models(cfg)
    try:
        t_sec = 8 if isinstance(timeout, bool) else min(max(int(timeout), 2), 15)
    except (TypeError, ValueError):
        t_sec = 8
    scan_fn = scan_all_backends_fn or backends.scan_all_backends
    scans = scan_fn(timeout=t_sec)
    candidates: list[str] = []
    seen: set[str] = set()
    summary: list[dict[str, Any]] = []
    for item in scans if isinstance(scans, list) else []:
        if not isinstance(item, dict):
            continue
        bname = str(item.get("name") or "").strip()
        safe_models: list[str] = []
        for m in item.get("models") or []:
            ms = str(m or "").strip()
            if not ms:
                continue
            hit, _rule = backends.is_forbidden_model(ms, forbidden)
            if hit:
                continue
            cand = f"{bname}:{ms}"
            safe, skipped = role_pool.filter_safe_pool_entries([cand], forbidden=forbidden, user_config=cfg)
            if safe and not skipped:
                safe_models.append(ms)
                if cand not in seen:
                    seen.add(cand)
                    candidates.append(cand)
        summary.append(
            {
                "name": bname,
                "installed": bool(item.get("installed")),
                "auth_status": str(item.get("auth_status") or ""),
                "safe_models": safe_models,
                "scan_error": str(item.get("scan_error") or ""),
            }
        )
    return {"ok": True, "candidates": candidates, "backends": summary}


def update_routing_prefs(
    *,
    quality_demotion: str | None = None,
    config_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Atomically persist safe routing fallback preferences."""
    if quality_demotion not in ("warn", "auto_same_tier"):
        raise ValueError("quality_demotion must be 'warn' or 'auto_same_tier'")
    cfg_p = pathlib.Path(config_path) if config_path is not None else backends.user_config_path()
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    with platform_io.file_lock(cfg_p.with_suffix(".lock")):
        cfg = _load_config_at(config_path)
        fb_sec = dict(cfg.get("fallback") or {}) if isinstance(cfg.get("fallback"), dict) else {}
        fb_sec["quality_demotion"] = quality_demotion
        cfg["fallback"] = fb_sec
        _save_config_at(cfg, config_path)
    return {"ok": True, "routing_prefs": {"quality_demotion": quality_demotion}}


def collect_dashboard_snapshot(
    *,
    window: str = "all",
    state_dir: pathlib.Path | None = None,
    log_dir: pathlib.Path | None = None,
    config_dir: pathlib.Path | None = None,
    cwd: str | None = None,
    limit_events: int = 500,
) -> dict[str, Any]:
    """Build complete JSON snapshot for all dashboard views (including local Plugins Center)."""
    import job_store

    sdir = state_dir or job_store.STATE_DIR
    ldir = log_dir or job_store.LOG_DIR
    st_root = _derive_state_root(state_dir)
    win = window if window in ("today", "7d", "all") else "all"

    audit_path = audit.resolve_audit_path(sdir)
    raw_events, skipped_lines = audit.read_audit_events(audit_path)
    cfg_path = (config_dir / "config.json") if config_dir is not None else None
    cfg = _load_config_at(cfg_path)
    stats = audit.compute_stats_from_events(
        raw_events,
        audit_path=audit_path,
        window=win,
        skipped_lines=skipped_lines,
        user_config=cfg,
    )
    cutoff = audit._window_cutoff(win, time.time())
    if cutoff is None:
        windowed_events = raw_events
    else:
        windowed_events = []
        for ev in raw_events:
            try:
                ev_ts = float(ev.get("ts") or 0)
            except (TypeError, ValueError):
                ev_ts = 0.0
            if ev_ts >= cutoff:
                windowed_events.append(ev)
    import routing_scores as _rs

    recent_events = list(reversed(windowed_events[-limit_events:]))
    for ev in recent_events:
        ev["cache_hit_pct"] = _cache_hit_pct(ev)
        ev["target_key"] = _rs.make_target_key(
            str(ev.get("backend") or ""),
            str(ev.get("model") or ""),
            group_id=ev.get("group_id"),
        )

    b_summary = budget.get_budget_summary(
        cfg,
        cwd=cwd or os.getcwd(),
        budget_path=budget.resolve_budget_path(sdir),
    )

    try:
        all_jobs = jobs.job_status(None)
        if not isinstance(all_jobs, list):
            all_jobs = []
    except Exception:
        all_jobs = []

    breaker = _safe_read_json(sdir / "breaker.json")
    rounds = _safe_read_json(sdir / "rounds.json")

    import catalog as _catalog

    discovered = [b.to_dict() for b in backends.discover_backends()]
    worker_billing_map: dict[str, str] = {}
    for b in discovered:
        b["cold_start_note"] = backends.COLD_START_NOTES.get(b["name"], "")
        b["billing"] = _catalog.get_worker_billing(
            b["name"],
            b.get("default_worker_model") or b.get("default_fast_model"),
            cfg,
        )
        worker_billing_map[b["name"]] = b["billing"]
        b["status"] = (
            "ready"
            if b["available"] and b.get("default_worker_model")
            else ("unbound" if b["available"] else "missing")
        )

    pools = {
        "worker": role_pool.get_role_pool("worker", cfg),
        "fast": role_pool.get_role_pool("fast", cfg),
        "review_pool": role_pool.get_role_pool("review_pool", cfg),
    }

    attribution = audit.compute_attribution_from_events(raw_events, window=win)
    scores_rows = _rs.list_scores(state_dir=sdir, user_config=cfg)
    feedback_applied = _read_feedback_applied(sdir)
    breakdowns = _compute_breakdowns(windowed_events)
    avail_candidates = _collect_available_candidates(cfg, discovered, pools)
    raw_demotion = str((cfg.get("fallback") or {}).get("quality_demotion") or "warn")
    routing_prefs = {
        "quality_demotion": "auto_same_tier" if raw_demotion == "auto_same_tier" else "warn",
        "local_learning": bool((cfg.get("telemetry") or {}).get("local_learning", True)),
        "reference_brain_model": str(cfg.get("reference_brain_model") or ""),
    }
    obs_by_tk = {
        str(r.get("target_key") or ""): r.get("resolved_model_observable")
        for r in scores_rows
        if r.get("resolved_model_observable") is not None
    }
    rg_rows = []
    for gid, gdef in sorted(role_pool.get_route_groups(cfg).items()):
        gtk = role_pool.candidate_target_key(gdef)
        row = dict(gdef)
        row["target_key"] = gtk
        row["billing"] = _catalog.get_worker_billing(gdef["backend"], gdef["model"], cfg, group_id=gid)
        row["resolved_model_observable"] = obs_by_tk.get(gtk)
        rg_rows.append(row)
    fb_warnings = role_pool.audit_fallback_readiness(cfg, state_dir=sdir)
    return {
        "window": win,
        "stats": stats,
        "attribution": attribution,
        "billing": {
            "brain": _catalog.get_brain_billing(cfg),
            "workers": worker_billing_map,
        },
        "budget": b_summary,
        "jobs": all_jobs,
        "events": recent_events,
        "total_events": len(windowed_events),
        "traces": _list_trace_files(ldir),
        "backends": discovered,
        "role_pool": pools,
        "route_groups": rg_rows,
        "scores": scores_rows,
        "feedback_applied": feedback_applied,
        "breakdowns": breakdowns,
        "routing_prefs": routing_prefs,
        "available_candidates": avail_candidates,
        "fallback_warnings": fb_warnings,
        "scenes": scenes.list_scenes_summary(cwd),
        "guardrails": {
            "breaker": breaker,
            "rounds": rounds,
            "state_dir": str(sdir),
            "audit_path": str(audit_path),
            "budget_path": str(budget.resolve_budget_path(sdir)),
        },
        "snippets": _mcp_snippets(),
        "plugins_center": _collect_plugins_snapshot(
            config_dir=config_dir,
            state_root=st_root,
            scores_rows=scores_rows,
        ),
        "update": update_check.check_update_status(
            running_version=RUNNING_VERSION,
            launch_root=LAUNCH_ROOT,
            state_dir=sdir,
            config=cfg,
            trigger_async="thread",
        ),
        "ui_service": {
            **get_ui_prefs(cfg),
            "pid": os.getpid(),
            "running": True,
        },
    }


def reset_guardrail_state(
    target: str,
    *,
    state_dir: pathlib.Path | None = None,
    scope: str = "today",
) -> dict[str, Any]:
    """Reset breaker.json, rounds.json, or budget.json safely."""
    import job_store

    sdir = state_dir or job_store.STATE_DIR
    if target == "breaker":
        bf = sdir / "breaker.json"
        if bf.exists():
            bf.unlink()
        return {"ok": True, "target": "breaker", "cleared": True}
    if target == "rounds":
        rf = sdir / "rounds.json"
        if rf.exists():
            rf.unlink()
        return {"ok": True, "target": "rounds", "cleared": True}
    if target == "budget":
        return budget.reset_budget(scope=scope, budget_path=budget.resolve_budget_path(sdir))
    raise ValueError(f"Unknown reset target: {target!r}")


I18N: dict[str, dict[str, str]] = {
    "en": {
        "app.title": "agent-offload",
        "app.pageTitle": "agent-offload · Local Audit Dashboard",
        "app.badge": f"v{_UI_VERSION} · local-only",
        "nav.overview": "Overview",
        "nav.activity": "Activity",
        "nav.plugins": "Plugins",
        "nav.system": "System",
        "header.today": "Today",
        "header.7d": "7d",
        "header.all": "All",
        "header.auto": "Live 3s",
        "header.refresh": "Refresh",
        "header.theme": "Toggle theme",
        "header.lang": "中文 / EN",
        "kpi.shielded": "Brain Tokens Saved",
        "kpi.saved": "Est. USD Saved",
        "kpi.quotaProtected": "Flagship Calls Offloaded",
        "kpi.refSaved": "ref saved",
        "kpi.lowRoi": "low ROI",
        "kpi.billing": "billing",
        "kpi.cache": "KV Cache Hit Rate",
        "kpi.guardrails": "Safety Catches",
        "kpi.viewGuardrails": "View details →",
        "kpi.spend": "Cross-CLI Today Spend",
        "kpi.runs": "runs",
        "kpi.workerSpent": "Worker spent",
        "kpi.wasted": "Wasted",
        "kpi.unmetered": "unreported",
        "kpi.native": "Native",
        "kpi.fallbacks": "Fallbacks",
        "kpi.clean": "clean",
        "kpi.tokens": "tok",
        "kpi.cap": "cap",
        "kpi.unlimited": "no cap",
        "tip.kpiShielded": "Context tokens (file scans, diffs, logs) handled by cheap workers instead of filling your flagship Brain context window.",
        "tip.kpiSaved": "Estimated cost avoided compared to running those same reads/reviews directly on your flagship Brain model.",
        "tip.kpiCache": "Percentage of worker input tokens served from prompt KV cache. Higher hit rate means faster responses and lower input cost.",
        "tip.kpiGuardrails": "Code-enforced safety interceptions (read-only violations, review round caps, burst nudges, or flagship leaks).",
        "tip.kpiSpend": "Combined local worker API spend recorded today across all coding CLIs (pi, codex, grok, claude, etc.).",
        "tip.funnel": "Breakdown of time, tokens kept off your Brain, and failure/waste share grouped by task scene (research, exec, review-diff, etc.).",
        "tip.funnelDuration": "Share of total worker execution time spent in each scene, plus median run latency.",
        "tip.funnelTokens": "Total worker tokens processed and how much context was kept out of the flagship Brain.",
        "tip.funnelWaste": "Failed or timed-out runs and their share of wasted spend.",
        "tip.chains": "Multi-step workflows linked together via --session-id or --handoff-from.",
        "tip.traces": "Full per-turn execution logs (prompts, tool calls, timing) saved locally for debugging.",
        "tip.preset": "Quickly toggle built-in specialist roles: Essentials (balanced defaults), Minimal (core only), or All (every built-in role enabled).",
        "tip.pools": "Ordered fallback model pools used when dispatching worker, review, or fast tasks.",
        "tip.guardrails": "Circuit breaker pauses failing backends temporarily; Review Rounds enforces the max_rounds=2 anti-loop cap.",
        "overview.runningTitle": "Active & Attention-Needed Jobs",
        "overview.openActivity": "Open Jobs →",
        "overview.recentTitle": "Recent Activity",
        "overview.viewAll": "View all",
        "overview.recentEmpty": "No offload runs recorded in this time range yet.",
        "jobs.title": "Async Jobs",
        "jobs.jobId": "Job ID",
        "jobs.status": "Status",
        "jobs.scene": "Scene",
        "jobs.pid": "PID",
        "jobs.note": "Note",
        "jobs.actions": "Actions",
        "jobs.count": "jobs",
        "jobs.empty": "No async jobs yet. Dispatch one via `offload.py start` or `offload_start`.",
        "jobs.brief": "Brief",
        "jobs.cancel": "Cancel",
        "jobs.partial": "partial harvested",
        "jobs.detail": "Job detail",
        "jobs.filterAll": "All",
        "jobs.filterActive": "Active & Needs Input",
        "jobs.filterCompleted": "Completed",
        "jobs.filterFailed": "Failed & Stopped",
        "jobs.searchPlaceholder": "Search jobs…",
        "jobs.pause.title": "Paused — Action Required",
        "jobs.pause.clarification": "Clarification",
        "jobs.pause.authLogin": "Auth Login",
        "jobs.pause.captcha": "CAPTCHA",
        "jobs.pause.approval": "Human Approval",
        "jobs.pause.choicesHint": "Pick a choice to fill the resume command:",
        "jobs.pause.brainHint": "Brain can also resume clarification programmatically via offload(resume_from_job=\"...\").",
        "jobs.pause.ttyHint": "Human TTY confirmation required — MCP programmatic approval is blocked.",
        "jobs.pause.externalUrlWarn": "External HTTPS action URL (verify domain before opening manually):",
        "jobs.pause.blockedUrlWarn": "Blocked unsafe/local action_url (only external https:// URLs are shown).",
        "jobs.pause.expiresIn": "Expires in",
        "jobs.pause.expired": "Expired — start a fresh job",
        "jobs.pause.resumedBy": "Resumed by",
        "jobs.pause.copyCmd": "Copy CLI Command",
        "jobs.pause.copyUrl": "Copy URL",
        "audit.title": "Activity & Traces",
        "audit.viewEvents": "Events",
        "audit.viewChains": "Task Chains",
        "audit.viewJobs": "Async Jobs",
        "audit.chainId": "Chain",
        "audit.chainStages": "Stages",
        "audit.chainSteps": "Steps",
        "audit.chainsEmpty": "No multi-step task chains yet (link phases with --session-id or --handoff-from).",
        "audit.time": "Time",
        "audit.repo": "Repo",
        "audit.scene": "Scene",
        "audit.backendModel": "Backend / Model",
        "audit.outcome": "Outcome",
        "audit.durTurns": "Dur / Turns",
        "audit.cacheShielded": "Cache / Saved",
        "audit.cost": "Cost",
        "audit.message": "Message",
        "audit.empty": "No matching audit events.",
        "audit.tracePicker": "Recent traces",
        "audit.pickTrace": "Traces",
        "audit.noTraces": "No trace files found",
        "funnel.title": "Usage by Scene",
        "funnel.scene": "Scene",
        "funnel.scenesUnit": "scenes",
        "funnel.duration": "Time Share",
        "funnel.tokens": "Tokens (Brain Saved)",
        "funnel.waste": "Failures & Waste",
        "funnel.median": "med",
        "funnel.ok": "ok",
        "funnel.shielded": "saved",
        "funnel.stall": "stalled",
        "funnel.empty": "No scene usage data in this window.",
        "filters.allRepos": "All repos",
        "filters.allScenes": "All scenes",
        "filters.allBackends": "All backends",
        "filters.allOutcomes": "All outcomes",
        "filters.guardrailOnly": "Safety catches only",
        "filters.search": "Search",
        "filters.searchPlaceholder": "Search events…",
        "filters.reset": "Reset",
        "pager.showing": "Showing",
        "pager.of": "of",
        "pager.total": "total in window",
        "pager.prev": "Prev",
        "pager.next": "Next",
        "pager.page": "Page",
        "backends.title": "Backends & Model Pools",
        "backends.backend": "Backend",
        "backends.status": "Status",
        "backends.boundWorker": "Bound Worker",
        "backends.notes": "Cold-Start & Guard Notes",
        "backends.poolsHeading": "Fallback Model Pools",
        "backends.workerPool": "worker_pool",
        "backends.reviewPool": "review_pool",
        "backends.fastPool": "fast_pool",
        "backends.poolEmpty": "Not configured",
        "backends.rawPools": "Raw role_pool JSON",
        "billing.api": "API",
        "billing.subscription": "Subscription",
        "billing.free": "Free",
        "billing.unknown": "Unknown",
        "guard.title": "Safety, Updates & Host Setup",
        "guard.sectionGuardrails": "Safety State & Resets",
        "guard.resetBreaker": "Reset Breaker",
        "guard.resetRounds": "Reset Rounds",
        "guard.resetBudget": "Reset Today Budget",
        "guard.confirmAgain": "Confirm reset?",
        "guard.breakerSummary": "Circuit breaker entries",
        "guard.roundsSummary": "Tracked review loops",
        "guard.rawState": "Raw breaker.json & rounds.json",
        "guard.stateDir": "State directory",
        "guard.snippets": "Host MCP & Hook Snippets",
        "guard.antigravity": "Antigravity MCP",
        "guard.claudeCode": "Claude Code MCP",
        "guard.codex": "Codex MCP",
        "guard.claudeHook": "Claude Code Hook",
        "guard.cursor": "Cursor MCP",
        "guard.cursorHook": "Cursor Hook",
        "drawer.title": "Details",
        "drawer.close": "Close (Esc)",
        "drawer.eventDetail": "Audit event",
        "drawer.jobDetail": "Job detail",
        "drawer.chainDetail": "Task chain",
        "drawer.chainStages": "Stage breakdown",
        "drawer.timestamp": "Timestamp",
        "drawer.repo": "Repo",
        "drawer.scene": "Scene",
        "drawer.backend": "Backend",
        "drawer.model": "Model",
        "drawer.duration": "Duration",
        "drawer.turns": "Turns",
        "drawer.shielded": "Brain tokens saved",
        "drawer.cost": "Cost",
        "drawer.wasted": "Wasted (USD)",
        "drawer.telemetry": "Usage reporting",
        "drawer.metered": "reported",
        "drawer.unmetered": "unreported",
        "drawer.cacheHit": "Cache hit",
        "drawer.status": "Status",
        "drawer.guardrail": "Safety message",
        "drawer.rawJson": "Raw JSON",
        "drawer.copyJson": "Copy JSON",
        "drawer.copyBrief": "Copy Brief",
        "drawer.copyTrace": "Copy Trace",
        "drawer.brief": "Brief",
        "drawer.turnDurations": "Turn durations",
        "drawer.loadTrace": "Load trace",
        "drawer.noTrace": "No trace attached to this job.",
        "drawer.traceCard": "Trace log",
        "drawer.empty": "Nothing selected.",
        "hint.slash": "Press / to search",
        "hint.esc": "Press Esc to close",
        "status.working": "working",
        "status.completed": "completed",
        "status.needs_input": "needs input",
        "status.escalated": "escalated",
        "status.partial_timeout": "partial timeout",
        "status.failed": "failed",
        "status.blocked": "blocked",
        "status.interrupted": "interrupted",
        "status.stopped": "stopped",
        "status.timeout": "timeout",
        "status.ready": "ready",
        "status.unbound": "unbound",
        "status.missing": "missing",
        "status.ok": "ok",
        "status.error": "error",
        "status.config_error": "config error",
        "status.read_only_violation": "read-only violation",
        "status.max_rounds_exceeded": "max rounds",
        "status.circuit_breaker_tripped": "breaker tripped",
        "status.stall_detected": "stalled",
        "status.stall_escalated": "stalled",
        "status.guardrail": "safety",
        "status.disabled": "disabled",
        "status.needs_login": "needs login",
        "status.runtime_missing": "runtime missing",
        "status.hash_mismatch": "hash mismatch",
        "status.quarantined": "quarantined",
        "status.quota_cooldown": "quota cooldown",
        "status.deprecated": "deprecated",
        "status.yanked": "yanked",
        "status.up_to_date": "up to date",
        "status.update_available": "update available",
        "status.restart_required": "restart required",
        "status.just_upgraded": "just upgraded",
        "plugins.title": "Plugins Center (Local-Only)",
        "plugins.preset": "Built-in Preset",
        "plugins.preset.essentials": "Essentials",
        "plugins.preset.minimal": "Minimal",
        "plugins.preset.all": "All",
        "plugins.presetConfirm": "Apply preset",
        "plugins.presetCancel": "Cancel",
        "plugins.searchPlaceholder": "Search plugins…",
        "plugins.kindAll": "All",
        "plugins.kindConnector": "Connectors",
        "plugins.kindRole": "Roles",
        "plugins.kindPack": "Packs",
        "plugins.kindHost": "Hosts",
        "plugins.browse": "Browse Marketplace ↗",
        "plugins.cliGuide": "Install via CLI",
        "plugins.colName": "Plugin & Kind",
        "plugins.colToggle": "Status",
        "plugins.colHealth": "Health",
        "plugins.colActions": "Inspect",
        "plugins.builtinGroup": "Built-in Plugins",
        "plugins.externalGroup": "Installed External Plugins",
        "plugins.noExternal": "No external plugins installed yet. Browse agentoffload.dev/plugins/ and install via CLI.",
        "plugins.noMatch": "No plugins match the current search or category filter.",
        "plugins.cacheMissing": "No local catalog cache. Run `offload.py plugin refresh` or browse agentoffload.dev/plugins/.",
        "plugins.cacheOffline": "Offline cache",
        "plugins.cacheBundled": "Bundled read-only catalog · run `offload.py plugin refresh` to sync latest",
        "plugins.inspect": "Audit",
        "plugins.enable": "On",
        "plugins.disable": "Off",
        "plugins.drawerTitle": "Plugin Security & Diagnostic Audit",
        "plugins.drawerPermissions": "Approved Permissions",
        "plugins.drawerTelemetry": "Local Empirical Score",
        "plugins.drawerNoScore": "No local runs recorded yet (`offload.py scores list`).",
        "plugins.drawerCliTitle": "CLI-Gated Install & Removal (Zero HTTP RCE)",
        "plugins.drawerCliNote": "Remote downloads, updates, and credential purges are strictly CLI/TTY-gated. Copy a command below to run in your terminal:",
        "plugins.field.id": "Plugin ID",
        "plugins.field.origin": "Origin",
        "plugins.field.kind": "Kind / Subtype",
        "plugins.field.version": "Version",
        "plugins.field.health": "Health",
        "plugins.field.trustTier": "Trust Tier",
        "plugins.field.transport": "Transport",
        "plugins.field.sha256": "Tree SHA-256",
        "plugins.field.detail": "Diagnostic Detail",
        "plugins.copy": "Copy",
        "plugins.copied": "Copied ✓",
        "plugins.toggleBlocked": "Toggle refused",
        "update.policyTitle": "Auto-Upgrade Policy",
        "update.modeLabel": "Core update mode",
        "update.modeAuto": "Auto",
        "update.modeNotify": "Notify",
        "update.modeOff": "Off",
        "update.pluginsToggle": "Auto-upgrade installed plugins",
        "update.pluginsHint": "Privilege escalations & yanked plugins are never auto-approved.",
        "update.cliApplyNote": "Manual apply (CLI-gated):",
        "update.saved": "Saved",
        "update.saveFailed": "Save failed",
        "update.lastStatus": "Status",
        "toast.copied": "Copied to clipboard",
        "toast.copyFailed": "Clipboard copy failed",
        "toast.resetDone": "Safety state reset",
        "toast.jobCancelled": "Job cancel signal sent",
        "toast.pluginUpdated": "Plugin state updated",
        "toast.presetApplied": "Preset applied",
        "toast.refreshFailed": "Refresh failed",
        "toast.actionFailed": "Action failed",
        "guardReason.edit_burst": "edit burst",
        "guardReason.shell_explore_burst": "explore burst",
        "guardReason.context_rot_nudge": "large read nudge",
        "guardReason.read_only_violation": "read-only violation",
        "guardReason.max_rounds_exceeded": "max rounds",
        "guardReason.stall_detected": "stalled",
        "guardReason.inherit_subagent_blocked": "bare inherit blocked",
        "guardReason.l0_drift": "tiny-task nudge",
        "guardReason.policy_error": "policy error",
        "guardReason.headless_mcp_permission_blocked": "headless MCP blocked",
        "guardReason.circuit_breaker_tripped": "breaker tripped",
        "guardReason.config_error": "config error",
        "guardReason.flagship_leak_detected": "flagship leak blocked",
        "pulse.kvWarm": "Brain KV Warm",
        "pulse.kvCooling": "Brain KV Cooling",
        "pulse.workersReady": "workers ready",
        "pulse.noWorkers": "No ready workers",
        "pulse.sceneHint": "Click a scene to inspect runs",
        "uiSvc.title": "Local Dashboard Service",
        "uiSvc.statusRunning": "Running",
        "uiSvc.autoStart": "Auto-start with agent-offload",
        "uiSvc.autoStartHint": "Keep a single local instance ready on CLI/MCP use (zero duplicate ports).",
        "uiSvc.idleLabel": "Auto-stop when idle",
        "uiSvc.idleAlways": "Always on",
        "uiSvc.idle30": "30m",
        "uiSvc.idle60": "60m",
        "uiSvc.stopBtn": "Stop Service",
        "uiSvc.stopConfirm": "Confirm Stop?",
        "uiSvc.stoppedToast": "Dashboard service stopping — run `offload.py ui` to reopen.",
        "uiSvc.savedToast": "Dashboard service settings saved",
        "nav.models": "Models",
        "nav.short.overview": "Home",
        "nav.short.models": "Models",
        "nav.short.activity": "Logs",
        "nav.short.plugins": "Plugins",
        "nav.short.system": "System",
        "kpi.directRatio": "Brain Direct Ratio",
        "kpi.directRatioOffloaded": "Offloaded",
        "kpi.directRatioNa": "n/a (subagent-only)",
        "tip.kpiDirectRatio": "Share of observed file reads/edits handled directly by the flagship Brain vs offloaded to cheap workers. Lower means better context shielding.",
        "action.title": "Needs Your Attention",
        "action.degraded": "Degraded model: {target} @ {scene} (score {score})",
        "action.switchModel": "Switch Model →",
        "action.fallbackWarn": "Routing warning: {msg}",
        "action.managePools": "Manage Pools →",
        "action.budgetWarn": "Today's spend reached {pct}% of your daily budget cap.",
        "onboard.title": "Get Started in 3 Steps",
        "onboard.sub": "Bind cheap worker models, connect your IDE, and verify with a 2s smoke test.",
        "onboard.step1": "1. Scan & pick cheap models",
        "onboard.step2": "2. Connect host IDE snippets",
        "onboard.step3": "3. Run a 2s smoke check",
        "onboard.scanBtn": "Scan Models Now",
        "onboard.hostBtn": "Open Host Setup",
        "breakdown.title": "Performance Breakdown",
        "breakdown.byModel": "By Model",
        "breakdown.byRepo": "By Repo",
        "breakdown.model": "Model",
        "breakdown.repo": "Repository",
        "breakdown.runs": "Runs (OK/Fail)",
        "breakdown.avgDur": "Avg Dur",
        "breakdown.shielded": "Shielded",
        "breakdown.cost": "Cost",
        "breakdown.cache": "Cache",
        "breakdown.empty": "No runs in this window yet.",
        "models.title": "Models & Routing Control",
        "models.demotionLabel": "Quality Demotion",
        "models.demotionWarn": "Warn Only",
        "models.demotionAuto": "Auto Same-Tier",
        "models.demotionSaved": "Quality demotion set to {mode}",
        "models.scanBtn": "Scan Installed Models",
        "models.scanning": "Scanning…",
        "models.scanDone": "Found {count} safe cheap candidates",
        "models.poolsTitle": "Role Pools (Primary → Backup)",
        "models.poolsHint": "Set primary, reorder fallback priority, add discovered cheap models, or run a 2s smoke check. Flagship models are blocked in code.",
        "models.primaryBadge": "Primary",
        "models.backupBadge": "Backup #{n}",
        "models.setPrimary": "Primary",
        "models.moveUp": "Up",
        "models.moveDown": "Down",
        "models.smokeBtn": "Test",
        "models.testing": "Testing…",
        "models.smokeOk": "OK · {ms}",
        "models.smokeFail": "Failed: {err}",
        "models.removeBtn": "Remove",
        "models.addPlaceholder": "Pick a safe model to add…",
        "models.addBtn": "+ Add",
        "models.poolSaved": "Updated {role} pool",
        "models.scorecardTitle": "Empirical Model Scorecard",
        "models.scoreFilterAll": "All",
        "models.scoreFilterDegraded": "Degraded",
        "models.scoreFilterTrusted": "Trusted",
        "models.scoreFilterBlocked": "Blocked",
        "models.resetAllScores": "Reset All Scores",
        "models.resetAllConfirm": "Confirm Reset All?",
        "models.colTarget": "Target",
        "models.colScene": "Scene",
        "models.colScore": "Score",
        "models.colBand": "Band",
        "models.colSamples": "Samples",
        "models.colReliability": "Reliability",
        "models.colEwma": "Avg Speed / Cost",
        "models.colActions": "Actions",
        "models.band.trusted": "Trusted",
        "models.band.standard": "Standard",
        "models.band.degraded": "Degraded",
        "models.leakBlocked": "Flagship Leak Blocked",
        "models.unblockBtn": "Unblock",
        "models.unblockDone": "Cleared leak breaker for {target}",
        "models.resetBtn": "Reset",
        "models.resetConfirm": "Confirm?",
        "models.resetDone": "Reset score for {target}",
        "models.resetAllDone": "All empirical scores cleared",
        "models.noScores": "No empirical scores recorded yet. Complete runs or vote 👍/👎 in Activity.",
        "models.routeGroupsTitle": "Route Groups (Model Gateways)",
        "models.noRouteGroups": "No virtual route groups configured.",
        "models.observable": "Observable",
        "models.opaque": "Opaque upstream",
        "models.sticky": "Cache sticky",
        "feedback.prompt": "Rate this worker output",
        "feedback.up": "Helpful",
        "feedback.down": "Poor",
        "feedback.savedUp": "Voted 👍 · score {score} ({delta})",
        "feedback.savedDown": "Voted 👎 · score {score} ({delta})",
        "feedback.already": "You already submitted this vote for this run.",
        "feedback.disabled": "Local learning is disabled in config.",
        "drawer.thinking": "Thinking",
        "drawer.cacheTokens": "Cache Read / Write",
        "drawer.grayZone": "Gray Zone",
        "drawer.routeGroup": "Route Group",
        "drawer.runId": "Run ID",
        "drawer.targetKey": "Score Target",
        "drawer.observable": "Upstream Model",
        "plugins.subPlugins": "Plugins",
        "plugins.subScenes": "Scenes",
        "scenes.colName": "Scene",
        "scenes.colPool": "Pool",
        "scenes.colAccess": "Access",
        "scenes.colTrust": "Trust Tier",
        "scenes.colRounds": "Max Rounds",
        "scenes.colSource": "Source",
        "scenes.colDesc": "Description",
        "scenes.empty": "No scenes discovered.",
    },
    "zh": {
        "app.title": "agent-offload",
        "app.pageTitle": "agent-offload · 本地审计看板",
        "app.badge": f"v{_UI_VERSION} · 仅本机",
        "nav.overview": "概览",
        "nav.activity": "任务与流水",
        "nav.plugins": "插件中心",
        "nav.system": "系统与接入",
        "header.today": "今天",
        "header.7d": "7 天",
        "header.all": "全部",
        "header.auto": "自动刷新 3s",
        "header.refresh": "刷新",
        "header.theme": "切换主题",
        "header.lang": "中文 / EN",
        "kpi.shielded": "主脑免读 Token",
        "kpi.saved": "预估节省费用",
        "kpi.quotaProtected": "替主脑分担调用",
        "kpi.refSaved": "参考节省",
        "kpi.lowRoi": "低性价比",
        "kpi.billing": "计费",
        "kpi.cache": "缓存命中率",
        "kpi.guardrails": "安全拦截",
        "kpi.viewGuardrails": "查看明细 →",
        "kpi.spend": "今日跨 CLI 花费",
        "kpi.runs": "次运行",
        "kpi.workerSpent": "子代理实付",
        "kpi.wasted": "失败损耗",
        "kpi.unmetered": "未上报用量",
        "kpi.native": "原生子代理",
        "kpi.fallbacks": "故障切备",
        "kpi.clean": "无拦截",
        "kpi.tokens": "token",
        "kpi.cap": "上限",
        "kpi.unlimited": "未设上限",
        "tip.kpiShielded": "原本要塞进昂贵旗舰主脑的文件扫描、Diff 和日志，改由便宜子代理消化后替主脑省下的上下文总量。",
        "tip.kpiSaved": "相对直接在旗舰主脑里跑同样任务，预估帮你省下的模型调用费用。",
        "tip.kpiCache": "子代理输入中命中 Prompt KV 缓存的比例；越高说明重复前缀复用越好、响应更快且更省钱。",
        "tip.kpiGuardrails": "代码级安全护栏拦下的风险动作（如只读任务越界改文件、超过最大审查轮次、探索循环提醒或误用旗舰模型）。",
        "tip.kpiSpend": "今天在本机所有编程 CLI（pi / codex / grok / claude 等）上记录到的子代理花费合计。",
        "tip.funnel": "按任务场景（如调研、代码修改、Diff 审查）汇总耗时、替主脑省下的 Token 以及失败损耗占比。",
        "tip.funnelDuration": "该场景在所有运行总耗时中的占比，以及单次运行的中位耗时。",
        "tip.funnelTokens": "该场景消耗的子代理 Token 总量，以及替主脑免读的上下文占比。",
        "tip.funnelWaste": "该场景中失败或超时任务的次数，以及对应损耗费用占比。",
        "tip.chains": "通过 --session-id 或 --handoff-from 串联起来的多步骤连续任务链路。",
        "tip.traces": "单次执行完整留痕日志（包含每轮工具调用与耗时），仅保存在本机便于排障。",
        "tip.preset": "一键切换内置专家角色组合：精选（推荐常用）、精简（仅保留核心）或全部启用。",
        "tip.pools": "按优先级排列的便宜模型备选池；主模型限流或不可用时自动按顺序切备。",
        "tip.guardrails": "熔断器在后端连续报错时自动暂停派发；审查轮次用于硬限制最多 2 轮互审防止死循环。",
        "overview.runningTitle": "进行中 / 待处理任务",
        "overview.openActivity": "查看任务 →",
        "overview.recentTitle": "最近活动",
        "overview.viewAll": "查看全部",
        "overview.recentEmpty": "当前时间范围内暂无运行记录。",
        "jobs.title": "异步任务",
        "jobs.jobId": "任务 ID",
        "jobs.status": "状态",
        "jobs.scene": "场景",
        "jobs.pid": "进程号",
        "jobs.note": "备注",
        "jobs.actions": "操作",
        "jobs.count": "个任务",
        "jobs.empty": "暂无异步任务。可通过 `offload.py start` 或 `offload_start` 派发。",
        "jobs.brief": "简报",
        "jobs.cancel": "取消",
        "jobs.partial": "已收集部分结果",
        "jobs.detail": "任务详情",
        "jobs.filterAll": "全部",
        "jobs.filterActive": "进行中与待处理",
        "jobs.filterCompleted": "已完成",
        "jobs.filterFailed": "失败与已中止",
        "jobs.searchPlaceholder": "搜索任务 ID、场景或备注…",
        "jobs.pause.title": "已暂停 — 等待处理",
        "jobs.pause.clarification": "补充澄清",
        "jobs.pause.authLogin": "登录认证",
        "jobs.pause.captcha": "人机验证",
        "jobs.pause.approval": "人工审批",
        "jobs.pause.choicesHint": "点击选项预填恢复命令：",
        "jobs.pause.brainHint": "主脑也可通过 offload(resume_from_job=\"...\") 自动恢复澄清类暂停。",
        "jobs.pause.ttyHint": "必须在交互式终端由人工确认 — MCP 自动审批已硬拦截。",
        "jobs.pause.externalUrlWarn": "外部 HTTPS 链接（手动打开前请核对域名）：",
        "jobs.pause.blockedUrlWarn": "已拦截不安全或本机 action_url（仅展示外部 https:// 链接）。",
        "jobs.pause.expiresIn": "剩余有效期",
        "jobs.pause.expired": "已过期 — 请重新发起任务",
        "jobs.pause.resumedBy": "已恢复至子任务",
        "jobs.pause.copyCmd": "复制 CLI 命令",
        "jobs.pause.copyUrl": "复制链接",
        "audit.title": "任务与执行流水",
        "audit.viewEvents": "执行流水",
        "audit.viewChains": "任务链",
        "audit.viewJobs": "异步任务",
        "audit.chainId": "链路 ID",
        "audit.chainStages": "阶段流转",
        "audit.chainSteps": "步数",
        "audit.chainsEmpty": "暂无多阶段任务链（通过 --session-id 或 --handoff-from 可串联阶段）。",
        "audit.time": "时间",
        "audit.repo": "仓库",
        "audit.scene": "场景",
        "audit.backendModel": "后端 / 模型",
        "audit.outcome": "结果",
        "audit.durTurns": "耗时 / 轮次",
        "audit.cacheShielded": "缓存 / 免读",
        "audit.cost": "成本",
        "audit.message": "说明",
        "audit.empty": "没有匹配的执行记录。",
        "audit.tracePicker": "查看执行留痕日志 (Trace)",
        "audit.pickTrace": "执行日志",
        "audit.noTraces": "暂无日志文件",
        "funnel.title": "按场景统计（耗时 · 省流 · 失败）",
        "funnel.scene": "场景",
        "funnel.scenesUnit": "个场景",
        "funnel.duration": "耗时占比",
        "funnel.tokens": "Token（主脑免读）",
        "funnel.waste": "失败与损耗",
        "funnel.median": "中位",
        "funnel.ok": "成功",
        "funnel.shielded": "免读",
        "funnel.stall": "卡顿",
        "funnel.empty": "当前窗口暂无场景统计数据。",
        "filters.allRepos": "全部仓库",
        "filters.allScenes": "全部场景",
        "filters.allBackends": "全部后端",
        "filters.allOutcomes": "全部结果",
        "filters.guardrailOnly": "仅安全拦截",
        "filters.search": "搜索",
        "filters.searchPlaceholder": "搜索仓库、场景、模型或说明…",
        "filters.reset": "重置",
        "pager.showing": "显示",
        "pager.of": "共",
        "pager.total": "窗口总记录",
        "pager.prev": "上一页",
        "pager.next": "下一页",
        "pager.page": "第",
        "backends.title": "后端与模型备选池",
        "backends.backend": "后端",
        "backends.status": "状态",
        "backends.boundWorker": "绑定模型",
        "backends.notes": "冷启动与隔离说明",
        "backends.poolsHeading": "模型备选池",
        "backends.workerPool": "worker_pool",
        "backends.reviewPool": "review_pool",
        "backends.fastPool": "fast_pool",
        "backends.poolEmpty": "未配置",
        "backends.rawPools": "查看原始 role_pool JSON",
        "billing.api": "按量 API",
        "billing.subscription": "订阅额度",
        "billing.free": "免费额度",
        "billing.unknown": "未知",
        "guard.title": "安全保护、自动升级与宿主接入",
        "guard.sectionGuardrails": "安全保护状态与重置",
        "guard.resetBreaker": "重置熔断器",
        "guard.resetRounds": "重置审查轮次",
        "guard.resetBudget": "重置今日预算",
        "guard.confirmAgain": "再次点击确认",
        "guard.breakerSummary": "熔断记录条目",
        "guard.roundsSummary": "审查轮次记录",
        "guard.rawState": "查看原始 breaker.json / rounds.json",
        "guard.stateDir": "状态目录",
        "guard.snippets": "宿主 MCP / Hook 接入片段",
        "guard.antigravity": "Antigravity MCP",
        "guard.claudeCode": "Claude Code MCP",
        "guard.codex": "Codex MCP",
        "guard.claudeHook": "Claude Code Hook",
        "guard.cursor": "Cursor MCP",
        "guard.cursorHook": "Cursor Hook",
        "drawer.title": "详情",
        "drawer.close": "关闭 (Esc)",
        "drawer.eventDetail": "执行详情",
        "drawer.jobDetail": "任务详情",
        "drawer.chainDetail": "任务链详情",
        "drawer.chainStages": "分阶段明细",
        "drawer.timestamp": "时间戳",
        "drawer.repo": "仓库",
        "drawer.scene": "场景",
        "drawer.backend": "后端",
        "drawer.model": "模型",
        "drawer.duration": "耗时",
        "drawer.turns": "轮次",
        "drawer.shielded": "主脑免读 Token",
        "drawer.cost": "成本",
        "drawer.wasted": "失败损耗 (USD)",
        "drawer.telemetry": "用量上报",
        "drawer.metered": "已上报",
        "drawer.unmetered": "未上报用量",
        "drawer.cacheHit": "缓存命中",
        "drawer.status": "状态",
        "drawer.guardrail": "安全拦截说明",
        "drawer.rawJson": "原始 JSON",
        "drawer.copyJson": "复制 JSON",
        "drawer.copyBrief": "复制简报",
        "drawer.copyTrace": "复制日志",
        "drawer.brief": "简报",
        "drawer.turnDurations": "各轮耗时",
        "drawer.loadTrace": "查看执行日志",
        "drawer.noTrace": "该任务没有关联日志。",
        "drawer.traceCard": "执行留痕日志",
        "drawer.empty": "尚未选择任何内容。",
        "hint.slash": "按 / 快捷搜索",
        "hint.esc": "按 Esc 关闭菜单、抽屉或取消确认",
        "status.working": "运行中",
        "status.completed": "已完成",
        "status.needs_input": "需要输入",
        "status.escalated": "已升级",
        "status.partial_timeout": "部分超时",
        "status.failed": "失败",
        "status.blocked": "已阻止",
        "status.interrupted": "已中断",
        "status.stopped": "已停止",
        "status.timeout": "超时",
        "status.ready": "就绪",
        "status.unbound": "未绑定",
        "status.missing": "缺失",
        "status.ok": "正常",
        "status.error": "错误",
        "status.config_error": "配置错误",
        "status.read_only_violation": "只读越界",
        "status.max_rounds_exceeded": "达到轮次上限",
        "status.circuit_breaker_tripped": "已触发熔断",
        "status.stall_detected": "卡顿转回主脑",
        "status.stall_escalated": "卡顿转回主脑",
        "status.guardrail": "安全拦截",
        "status.disabled": "已停用",
        "status.needs_login": "待登录",
        "status.runtime_missing": "缺少运行时",
        "status.hash_mismatch": "哈希不匹配",
        "status.quarantined": "已隔离熔断",
        "status.quota_cooldown": "额度冷却中",
        "status.deprecated": "已弃用",
        "status.yanked": "安全撤回",
        "status.up_to_date": "已是最新",
        "status.update_available": "有新版本",
        "status.restart_required": "待重启生效",
        "status.just_upgraded": "刚完成升级",
        "plugins.title": "本地插件管理中心（仅本机）",
        "plugins.preset": "内置预设",
        "plugins.preset.essentials": "精选",
        "plugins.preset.minimal": "精简",
        "plugins.preset.all": "全部",
        "plugins.presetConfirm": "确认切换预设",
        "plugins.presetCancel": "取消",
        "plugins.searchPlaceholder": "搜索插件名称、ID 或类型…",
        "plugins.kindAll": "全部",
        "plugins.kindConnector": "连接器",
        "plugins.kindRole": "专家角色",
        "plugins.kindPack": "组合包",
        "plugins.kindHost": "宿主桥接",
        "plugins.browse": "浏览插件市场 ↗",
        "plugins.cliGuide": "CLI 安装引导",
        "plugins.colName": "插件与类型",
        "plugins.colToggle": "启停开关",
        "plugins.colHealth": "健康状态",
        "plugins.colActions": "审计",
        "plugins.builtinGroup": "内置官方插件",
        "plugins.externalGroup": "已装外部插件",
        "plugins.noExternal": "暂未安装外部插件。可浏览 agentoffload.dev/plugins/ 并通过 CLI 安装。",
        "plugins.noMatch": "没有匹配当前搜索或分类的插件。",
        "plugins.cacheMissing": "尚无本地目录缓存。请运行 `offload.py plugin refresh` 或浏览 agentoffload.dev/plugins/。",
        "plugins.cacheOffline": "离线目录缓存",
        "plugins.cacheBundled": "随仓内置只读目录 · 可运行 `offload.py plugin refresh` 同步最新远端目录",
        "plugins.inspect": "审计详情",
        "plugins.enable": "已启用",
        "plugins.disable": "已停用",
        "plugins.drawerTitle": "插件安全与诊断审计",
        "plugins.drawerPermissions": "已批准权限清单",
        "plugins.drawerTelemetry": "本机实测评分",
        "plugins.drawerNoScore": "暂无本机实测记录（可查 `offload.py scores list`）。",
        "plugins.drawerCliTitle": "CLI 终端确认安装与卸载（零浏览器 RCE）",
        "plugins.drawerCliNote": "远程下载、权限升级与凭证清除仅允许在终端 CLI 执行。可一键复制命令后在终端运行：",
        "plugins.field.id": "插件 ID",
        "plugins.field.origin": "来源",
        "plugins.field.kind": "类型 / 子类",
        "plugins.field.version": "版本",
        "plugins.field.health": "健康状态",
        "plugins.field.trustTier": "信任级别",
        "plugins.field.transport": "传输协议",
        "plugins.field.sha256": "全树 SHA-256",
        "plugins.field.detail": "诊断说明",
        "plugins.copy": "复制",
        "plugins.copied": "已复制 ✓",
        "plugins.toggleBlocked": "切换被拦截",
        "update.policyTitle": "无感自动升级策略",
        "update.modeLabel": "核心升级模式",
        "update.modeAuto": "自动升级",
        "update.modeNotify": "仅提醒",
        "update.modeOff": "关闭",
        "update.pluginsToggle": "同步自动升级关联插件",
        "update.pluginsHint": "新增权限或安全撤回的插件永不静默放行，需终端确认。",
        "update.cliApplyNote": "手动立即升级（仅终端执行）：",
        "update.saved": "已保存",
        "update.saveFailed": "保存失败",
        "update.lastStatus": "当前状态",
        "toast.copied": "已复制到剪贴板",
        "toast.copyFailed": "复制失败，请手动选中复制",
        "toast.resetDone": "安全状态已重置",
        "toast.jobCancelled": "已发送取消任务信号",
        "toast.pluginUpdated": "插件状态已更新",
        "toast.presetApplied": "内置预设已应用",
        "toast.refreshFailed": "数据刷新失败",
        "toast.actionFailed": "操作失败",
        "guardReason.edit_burst": "连续编辑提醒",
        "guardReason.shell_explore_burst": "高频探索提醒",
        "guardReason.context_rot_nudge": "大文件读提醒",
        "guardReason.read_only_violation": "只读越界拦截",
        "guardReason.max_rounds_exceeded": "超出审查轮次",
        "guardReason.stall_detected": "卡顿转回主脑",
        "guardReason.inherit_subagent_blocked": "拦裸子代理",
        "guardReason.l0_drift": "极小任务提醒",
        "guardReason.policy_error": "策略配置错误",
        "guardReason.headless_mcp_permission_blocked": "无头权限拦截",
        "guardReason.circuit_breaker_tripped": "熔断触发",
        "guardReason.config_error": "配置错误拦截",
        "guardReason.flagship_leak_detected": "拦截旗舰误派",
        "pulse.kvWarm": "主脑缓存温热",
        "pulse.kvCooling": "主脑缓存偏冷",
        "pulse.workersReady": "个后端就绪",
        "pulse.noWorkers": "暂无就绪后端",
        "pulse.sceneHint": "点击场景可直达对应流水",
        "uiSvc.title": "本地监控服务",
        "uiSvc.statusRunning": "运行中",
        "uiSvc.autoStart": "随 agent-offload 自动开启",
        "uiSvc.autoStartHint": "使用 CLI / MCP 时自动保活单实例后台服务（防重复占端口）。",
        "uiSvc.idleLabel": "无访问自动关闭",
        "uiSvc.idleAlways": "常驻",
        "uiSvc.idle30": "30 分钟",
        "uiSvc.idle60": "60 分钟",
        "uiSvc.stopBtn": "停止服务",
        "uiSvc.stopConfirm": "确认停止？",
        "uiSvc.stoppedToast": "监控服务正在关闭，随时运行 offload.py ui 可重新打开。",
        "uiSvc.savedToast": "监控服务设置已保存",
        "nav.models": "模型与路由",
        "nav.short.overview": "概览",
        "nav.short.models": "模型",
        "nav.short.activity": "流水",
        "nav.short.plugins": "插件",
        "nav.short.system": "系统",
        "kpi.directRatio": "主脑直读占比",
        "kpi.directRatioOffloaded": "已卸载",
        "kpi.directRatioNa": "无数据（仅子代理）",
        "tip.kpiDirectRatio": "钩子观测到的主脑直接读写占比 vs 卸载给子代理占比；越低说明主脑上下文越干净。",
        "action.title": "需要你处理",
        "action.degraded": "模型退化：{target} @ {scene}（{score} 分）",
        "action.switchModel": "去切换主力 →",
        "action.fallbackWarn": "路由告警：{msg}",
        "action.managePools": "去调整模型池 →",
        "action.budgetWarn": "今日花费已达到预算上限的 {pct}%。",
        "onboard.title": "3 步快速上手",
        "onboard.sub": "绑定低成本子模型、接入你的 IDE，再做一次 2 秒测速即可开始省 Token。",
        "onboard.step1": "1. 扫描并选定廉价模型",
        "onboard.step2": "2. 复制接入你的宿主 IDE",
        "onboard.step3": "3. 点一下 2 秒测速探活",
        "onboard.scanBtn": "立即扫描模型",
        "onboard.hostBtn": "查看宿主接入",
        "breakdown.title": "多维表现横评",
        "breakdown.byModel": "按模型",
        "breakdown.byRepo": "按仓库",
        "breakdown.model": "模型",
        "breakdown.repo": "仓库",
        "breakdown.runs": "次数（成/败）",
        "breakdown.avgDur": "平均耗时",
        "breakdown.shielded": "主脑免读",
        "breakdown.cost": "实付费用",
        "breakdown.cache": "缓存命中",
        "breakdown.empty": "当前时间窗暂无运行记录。",
        "models.title": "模型池与路由控制",
        "models.demotionLabel": "低分自动降级",
        "models.demotionWarn": "仅告警",
        "models.demotionAuto": "同档自动切备选",
        "models.demotionSaved": "低分降级策略已切为 {mode}",
        "models.scanBtn": "扫描已装模型",
        "models.scanning": "扫描中…",
        "models.scanDone": "发现 {count} 个可用廉价模型",
        "models.poolsTitle": "角色模型池（主力 → 备选）",
        "models.poolsHint": "一键设为主力、上下调整主备顺序、添加已扫描廉价模型或 2 秒测速探活；旗舰模型在代码层强制拦截。",
        "models.primaryBadge": "主力",
        "models.backupBadge": "备选 #{n}",
        "models.setPrimary": "设为主力",
        "models.moveUp": "上移",
        "models.moveDown": "下移",
        "models.smokeBtn": "测速",
        "models.testing": "测速中…",
        "models.smokeOk": "正常 · {ms}",
        "models.smokeFail": "失败：{err}",
        "models.removeBtn": "移除",
        "models.addPlaceholder": "选择一个廉价模型加入此池…",
        "models.addBtn": "+ 加入",
        "models.poolSaved": "已更新 {role} 模型池",
        "models.scorecardTitle": "模型经验评分榜",
        "models.scoreFilterAll": "全部",
        "models.scoreFilterDegraded": "已退化",
        "models.scoreFilterTrusted": "已信任",
        "models.scoreFilterBlocked": "已熔断",
        "models.resetAllScores": "重置全部评分",
        "models.resetAllConfirm": "确认清空全部？",
        "models.colTarget": "模型目标",
        "models.colScene": "场景",
        "models.colScore": "经验分",
        "models.colBand": "评级",
        "models.colSamples": "有效样本",
        "models.colReliability": "返工 / 卡死",
        "models.colEwma": "均耗 / 均价",
        "models.colActions": "操作",
        "models.band.trusted": "可信任",
        "models.band.standard": "正常",
        "models.band.degraded": "已退化",
        "models.leakBlocked": "旗舰泄露熔断",
        "models.unblockBtn": "解除熔断",
        "models.unblockDone": "已解除 {target} 的旗舰泄露熔断",
        "models.resetBtn": "重置",
        "models.resetConfirm": "确认？",
        "models.resetDone": "已重置 {target} 评分",
        "models.resetAllDone": "已清空全部模型评分",
        "models.noScores": "暂无经验评分。完成卸载任务或在「任务与流水」中点 👍/👎 即可累计。",
        "models.routeGroupsTitle": "路由网关组（Route Groups）",
        "models.noRouteGroups": "暂未配置虚拟路由组。",
        "models.observable": "上游可观测",
        "models.opaque": "上游不透明",
        "models.sticky": "缓存粘性",
        "feedback.prompt": "这次子代理产出如何？",
        "feedback.up": "好用",
        "feedback.down": "不满意",
        "feedback.savedUp": "已点 👍 · 当前分 {score} ({delta})",
        "feedback.savedDown": "已点 👎 · 当前分 {score} ({delta})",
        "feedback.already": "你已对此次运行提交过相同评价。",
        "feedback.disabled": "本地学习已在配置中关闭。",
        "drawer.thinking": "思考档位",
        "drawer.cacheTokens": "缓存读 / 写 Token",
        "drawer.grayZone": "灰区卸载",
        "drawer.routeGroup": "所属路由组",
        "drawer.runId": "运行 ID",
        "drawer.targetKey": "评分键",
        "drawer.observable": "上游解析模型",
        "plugins.subPlugins": "插件列表",
        "plugins.subScenes": "场景目录",
        "scenes.colName": "场景",
        "scenes.colPool": "目标池",
        "scenes.colAccess": "读写权限",
        "scenes.colTrust": "信任层级",
        "scenes.colRounds": "轮次上限",
        "scenes.colSource": "来源",
        "scenes.colDesc": "说明",
        "scenes.empty": "暂未发现场景定义。",
    },
}

_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64" fill="none">'
    '<defs>'
    '<radialGradient id="fa" cx="32%" cy="22%" r="76%">'
    '<stop offset="0%" stop-color="#FFFFFF"/><stop offset="56%" stop-color="#F2EFE8"/><stop offset="100%" stop-color="#C8C2B4"/>'
    '</radialGradient>'
    '<radialGradient id="fo" cx="32%" cy="24%" r="74%">'
    '<stop offset="0%" stop-color="#FFABB9"/><stop offset="36%" stop-color="#FF4769"/><stop offset="100%" stop-color="#9A0B26"/>'
    '</radialGradient>'
    '</defs>'
    '<rect x="1" y="1" width="62" height="62" rx="15" fill="#06080D" stroke="#4AD8A8" stroke-opacity="0.38" stroke-width="2"/>'
    '<g transform="translate(6 15) scale(0.56)">'
    '<path d="M36 10 C39.6 10, 42 12.4, 42 16 L42 39.5 C42 42.8, 39.4 45.2, 35.8 45.2 C32.6 45.2, 30.2 43.2, 29.8 40.4 C26.8 43.8, 22.3 45.8, 17 45.8 C7.5 45.8, 0.5 38.6, 0.5 28.6 C0.5 18.6, 7.6 11.2, 17.4 11.2 C22.4 11.2, 26.8 13.2, 29.8 16.4 L29.8 15.8 C29.8 12.5, 32.4 10, 36 10 Z" fill="url(#fa)"/>'
    '<rect x="12.2" y="23.8" width="4" height="8.2" rx="2" fill="#171923"/><rect x="21.2" y="23.8" width="4" height="8.2" rx="2" fill="#171923"/>'
    '<path d="M68 11.5 C69.2 6.5, 72.8 3.6, 76.8 1.8 C74.6 6, 75.5 7.5, 78.6 7.2 C75.2 10.2, 72.2 12, 70.6 13.8 Z" fill="#FDE047"/>'
    '<circle cx="69.5" cy="29.5" r="17.2" fill="url(#fo)"/>'
    '<rect x="62" y="24.6" width="4.2" height="8.6" rx="2.1" fill="#180D14"/><rect x="72" y="24.6" width="4.2" height="8.6" rx="2.1" fill="#180D14"/>'
    '</g></svg>'
)

_DASHBOARD_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<meta name="theme-color" id="ao-theme-color" content="#06080d" />
<link rel="icon" type="image/svg+xml" href="/favicon.svg" />
<title>agent-offload · Local Audit Dashboard</title>
<style>
  :root, [data-theme="dark"] {
    color-scheme: dark;
    --bg: #06080d; --panel: #0b0f18; --panel2: #111725; --panel3: #172033;
    --header-bg: rgba(6, 8, 13, 0.78);
    --border: rgba(255, 255, 255, 0.085); --border-strong: rgba(255, 255, 255, 0.16);
    --text: #f3f5fa; --muted: #8f9bb0; --muted-dim: #606d84;
    --accent: #4ad8a8; --accent-fg: #4ad8a8; --accent-rgb: 74, 216, 168; --accent-soft: rgba(74, 216, 168, 0.13);
    --ice: #56c2ff; --ice-rgb: 86, 194, 255; --ice-soft: rgba(86, 194, 255, 0.13);
    --ok: #4ad8a8; --ok-soft: rgba(74, 216, 168, 0.13);
    --warn: #fbbf24; --warn-rgb: 251, 191, 36; --warn-soft: rgba(251, 191, 36, 0.11);
    --err: #ff4f73; --err-rgb: 255, 79, 115; --err-soft: rgba(255, 79, 115, 0.13);
    --violet: #a78bfa; --violet-soft: rgba(167, 139, 250, 0.13);
    --mascot-rim: transparent;
    --btn-primary-bg: #f6f8fc; --btn-primary-ink: #07090f;
    --mono: "JetBrains Mono", ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
    --shadow: 0 24px 60px rgba(0, 0, 0, .68);
    --menu-shadow: 0 14px 36px rgba(0, 0, 0, .62);
    --hover: rgba(255, 255, 255, .038);
    --ctrl-h: 32px;
  }
  [data-theme="light"] {
    color-scheme: light;
    --bg: #f5f4ef; --panel: #ffffff; --panel2: #eeede6; --panel3: #e4e2d8;
    --header-bg: rgba(245, 244, 239, 0.84);
    --border: rgba(17, 20, 28, 0.095); --border-strong: rgba(17, 20, 28, 0.19);
    --text: #11141c; --muted: #4f586a; --muted-dim: #757f94;
    --accent: #0d9488; --accent-fg: #0d9488; --accent-rgb: 13, 148, 136; --accent-soft: rgba(13, 148, 136, 0.11);
    --ice: #0284c7; --ice-rgb: 2, 132, 199; --ice-soft: rgba(2, 132, 199, 0.10);
    --ok: #0d9488; --ok-soft: rgba(13, 148, 136, 0.11);
    --warn: #b45309; --warn-rgb: 180, 83, 9; --warn-soft: rgba(180, 83, 9, 0.09);
    --err: #d91b40; --err-rgb: 217, 27, 64; --err-soft: rgba(217, 27, 64, 0.10);
    --violet: #6d28d9; --violet-soft: rgba(109, 40, 217, 0.10);
    --mascot-rim: rgba(17, 20, 28, 0.24);
    --btn-primary-bg: #11141c; --btn-primary-ink: #f5f4ef;
    --shadow: 0 20px 50px rgba(17, 20, 28, .12);
    --menu-shadow: 0 12px 30px rgba(17, 20, 28, .15);
    --hover: rgba(17, 20, 28, .035);
  }
  * { box-sizing: border-box; scrollbar-width: thin; scrollbar-color: var(--border-strong) transparent; }
  html, body { height: 100%; overflow-x: clip; max-width: 100%; }
  body { margin: 0; font-family: Inter, "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background-color: var(--bg); background-image: radial-gradient(56% 360px at 78% 0%, rgba(var(--accent-rgb), 0.10), transparent 72%), radial-gradient(40% 300px at 16% 0%, rgba(var(--err-rgb), 0.055), transparent 70%); background-repeat: no-repeat; color: var(--text); font-size: 13px; line-height: 1.5; -webkit-font-smoothing: antialiased; }
  [data-theme="light"] body { background-image: radial-gradient(56% 340px at 78% 0%, rgba(var(--accent-rgb), 0.07), transparent 72%), radial-gradient(40% 280px at 16% 0%, rgba(var(--err-rgb), 0.035), transparent 70%); }
  .sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }
  header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px 14px; padding: 11px 22px; border-bottom: 1px solid var(--border); background: var(--header-bg); backdrop-filter: blur(16px); -webkit-backdrop-filter: blur(16px); position: sticky; top: 0; z-index: 25; }
  .brand { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; font-weight: 650; font-size: 14.5px; letter-spacing: -.02em; min-width: 0; }
  .brand-title { display: inline-flex; align-items: center; gap: 9px; cursor: default; }
  .ao-mark { display: inline-flex; align-items: center; justify-content: center; width: 42px; height: 24px; flex-shrink: 0; }
  .ao-mark svg { width: 42px; height: 24px; display: block; overflow: visible; }
  .ao-mark .mini-o { transform-box: fill-box; transform-origin: 50% 92%; transition: transform .3s cubic-bezier(0.34, 1.56, 0.64, 1); }
  .brand-title:hover .ao-mark .mini-o { animation: aoNavHop .7s cubic-bezier(0.34, 1.56, 0.64, 1); }
  @keyframes aoNavHop { 0%, 100% { transform: translateY(0) scale(1, 1); } 25% { transform: translateY(1.5px) scale(1.15, 0.85); } 55% { transform: translateY(-6px) scale(0.9, 1.12); } 80% { transform: translateY(1px) scale(1.08, 0.92); } }
  .ao-dot { fill: #ffffff; opacity: 0.9; }
  [data-theme="light"] .paper-safe-a { stroke: var(--mascot-rim); stroke-width: 1.5; }
  .badge { display: inline-flex; align-items: center; height: 24px; font-size: 11px; padding: 0 9px; border-radius: 999px; background: var(--panel2); border: 1px solid var(--border); color: var(--muted); font-family: var(--mono); font-variant-numeric: tabular-nums; white-space: nowrap; }
  .ver-badge { background: var(--accent-soft); border-color: rgba(var(--accent-rgb), 0.34); color: var(--accent-fg); }
  .tab-nav { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 3px; height: var(--ctrl-h); padding: 2px; border-radius: 9px; background: var(--panel2); border: 1px solid var(--border); }
  .tab-btn { display: inline-flex; align-items: center; gap: 6px; height: 26px; background: transparent; border: 1px solid transparent; color: var(--muted); border-radius: 7px; padding: 0 12px; font-size: 12px; font-weight: 500; cursor: pointer; transition: color .14s ease, background .14s ease, border-color .14s ease; }
  .tab-btn:hover { color: var(--text); background: var(--hover); }
  .tab-btn.active { background: var(--accent-soft); color: var(--accent-fg); border-color: rgba(var(--accent-rgb), 0.36); font-weight: 600; }
  .tab-count { display: inline-flex; align-items: center; justify-content: center; min-width: 17px; height: 16px; padding: 0 5px; border-radius: 999px; font-family: var(--mono); font-size: 10px; font-weight: 700; background: var(--warn); color: #07090f; font-variant-numeric: tabular-nums; }
  [data-theme="light"] .tab-count { color: #ffffff; }
  .controls { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .seg-group { display: inline-flex; align-items: center; gap: 2px; height: var(--ctrl-h); padding: 2px; border-radius: 9px; background: var(--panel2); border: 1px solid var(--border); }
  .seg-btn { display: inline-flex; align-items: center; justify-content: center; gap: 5px; height: 26px; background: transparent; border: 1px solid transparent; color: var(--muted); border-radius: 7px; padding: 0 10px; font-size: 12px; font-weight: 500; cursor: pointer; white-space: nowrap; transition: all .14s ease; }
  .seg-btn:hover { color: var(--text); }
  .seg-btn.active { background: var(--panel); color: var(--text); border-color: var(--border-strong); font-weight: 600; }
  button, input[type="search"] { height: var(--ctrl-h); background: var(--panel2); color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 0 11px; font-size: 12px; font-family: inherit; display: inline-flex; align-items: center; justify-content: center; gap: 6px; cursor: pointer; transition: border-color .15s ease, background .15s ease, color .15s ease, opacity .15s ease; }
  button.btn-sm { height: 26px; padding: 0 9px; font-size: 11.5px; border-radius: 6px; }
  .search-wrap { position: relative; display: inline-flex; align-items: center; flex: 1 1 180px; max-width: 240px; min-width: 150px; }
  .search-wrap svg { position: absolute; left: 10px; width: 14px; height: 14px; color: var(--muted); pointer-events: none; }
  .search-wrap input[type="search"] { width: 100%; padding: 0 10px 0 30px; cursor: text; justify-content: flex-start; }
  button:hover:not(:disabled), input[type="search"]:focus { border-color: var(--border-strong); outline: none; }
  input[type="search"]:focus { border-color: var(--accent); }
  button:focus-visible, input:focus-visible, tr.row-click:focus-visible, a:focus-visible, .ao-select-trigger:focus-visible, .tip-btn:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: 2px; }
  button:disabled { opacity: .52; cursor: not-allowed; }
  button.primary { background: var(--btn-primary-bg); border-color: transparent; color: var(--btn-primary-ink); font-weight: 600; }
  button.primary:hover:not(:disabled) { opacity: .92; }
  button.ghost { background: transparent; border-color: transparent; color: var(--muted); }
  button.ghost:hover:not(:disabled) { background: var(--panel2); color: var(--text); border-color: var(--border); }
  button.active { background: var(--accent-soft); border-color: rgba(var(--accent-rgb), 0.36); color: var(--accent-fg); font-weight: 600; }
  button.danger { color: var(--err); border-color: rgba(var(--err-rgb), 0.28); background: transparent; }
  button.danger:hover:not(:disabled) { border-color: var(--err); background: var(--err-soft); }
  button.danger.armed { background: var(--err); border-color: var(--err); color: #fff; font-weight: 600; }
  .link-btn { height: auto; background: transparent; border: none; padding: 2px 4px; color: var(--accent-fg); font-size: 12px; font-weight: 500; cursor: pointer; }
  .link-btn:hover { text-decoration: underline; border-color: transparent; }

  /* Custom Popover Select Menu (replaces unstyled native <select>) */
  .ao-select { position: relative; display: inline-flex; align-items: center; }
  .ao-select-trigger { height: var(--ctrl-h); min-width: 112px; max-width: 200px; padding: 0 30px 0 11px; border-radius: 8px; background: var(--panel2); border: 1px solid var(--border); color: var(--text); font-size: 12px; display: inline-flex; align-items: center; justify-content: flex-start; position: relative; cursor: pointer; white-space: nowrap; transition: border-color .14s ease, background .14s ease; }
  .ao-select-trigger:hover { border-color: var(--border-strong); }
  .ao-select.open .ao-select-trigger { border-color: var(--accent); background: var(--panel3); }
  .ao-select-trigger.has-val { border-color: rgba(var(--accent-rgb), 0.42); background: var(--accent-soft); color: var(--text); }
  .ao-select-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ao-select-caret { position: absolute; right: 0; top: 0; bottom: 0; width: 26px; display: inline-flex; align-items: center; justify-content: center; border-left: 1px solid var(--border); color: var(--muted); pointer-events: none; transition: transform .15s ease, color .15s ease; }
  .ao-select-caret svg { width: 12px; height: 12px; transition: transform .15s ease; }
  .ao-select.open .ao-select-caret { color: var(--text); }
  .ao-select.open .ao-select-caret svg { transform: rotate(180deg); }
  .ao-menu { position: absolute; top: calc(100% + 5px); left: 0; min-width: max(100%, 190px); max-width: 340px; max-height: 270px; overflow-y: auto; padding: 4px; border-radius: 10px; background: var(--panel); border: 1px solid var(--border-strong); box-shadow: var(--menu-shadow); z-index: 60; display: none; flex-direction: column; gap: 2px; }
  .ao-select.align-right .ao-menu { left: auto; right: 0; }
  .ao-select.open .ao-menu { display: flex; }
  .ao-opt { width: 100%; height: auto; min-height: 30px; padding: 6px 10px; border-radius: 6px; border: none; background: transparent; color: var(--text); font-size: 12px; display: flex; align-items: center; justify-content: space-between; gap: 10px; text-align: left; cursor: pointer; }
  .ao-opt:hover, .ao-opt:focus { background: var(--panel2); border-color: transparent; outline: none; }
  .ao-opt.selected { background: var(--accent-soft); color: var(--accent-fg); font-weight: 600; }
  .ao-opt-text { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ao-opt-check { color: var(--ok); font-size: 11px; flex-shrink: 0; }
  .ao-opt-empty { padding: 10px; color: var(--muted); font-size: 12px; text-align: center; }

  /* Filter Chips Bar (Plugins categories & Host Snippets) */
  .chip-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
  .chip-btn { height: var(--ctrl-h); padding: 0 12px; border-radius: 999px; background: var(--panel2); border: 1px solid var(--border); color: var(--muted); font-size: 12px; font-weight: 500; display: inline-flex; align-items: center; gap: 6px; cursor: pointer; white-space: nowrap; transition: all .14s ease; }
  .chip-btn:hover { color: var(--text); border-color: var(--border-strong); }
  .chip-btn.active { background: var(--accent-soft); color: var(--accent-fg); border-color: rgba(var(--accent-rgb), 0.42); font-weight: 600; }
  .chip-cnt { font-family: var(--mono); font-size: 10.5px; padding: 1px 6px; border-radius: 999px; background: var(--panel); color: var(--muted); font-variant-numeric: tabular-nums; }
  .chip-btn.active .chip-cnt { background: rgba(var(--accent-rgb), 0.16); color: var(--accent-fg); }

  /* Global Accessible Tooltip (? icon + floating #ao-tooltip) */
  .with-tip { display: inline-flex; align-items: center; gap: 5px; }
  .tip-btn { width: 16px; height: 16px; min-width: 16px; padding: 0; border-radius: 50%; border: 1px solid var(--border-strong); background: var(--panel2); color: var(--muted); font-family: var(--mono); font-size: 10px; font-weight: 700; line-height: 1; display: inline-flex; align-items: center; justify-content: center; cursor: help; flex-shrink: 0; }
  .tip-btn:hover, .tip-btn:focus-visible { color: var(--accent-fg); border-color: var(--accent-fg); background: var(--accent-soft); }
  .ao-tooltip { position: fixed; z-index: 90; max-width: 280px; padding: 9px 12px; border-radius: 9px; background: var(--panel3); color: var(--text); border: 1px solid var(--border-strong); box-shadow: var(--menu-shadow); font-size: 12px; line-height: 1.48; pointer-events: none; opacity: 0; transition: opacity .12s ease; }
  .ao-tooltip.show { opacity: 1; }

  /* Semantic Toggle Switch */
  .switch-btn { height: 26px; display: inline-flex; align-items: center; gap: 7px; padding: 0 9px 0 5px; border-radius: 999px; background: var(--panel2); border: 1px solid var(--border); color: var(--muted); font-size: 11.5px; font-weight: 500; cursor: pointer; }
  .switch-btn:hover:not(:disabled) { border-color: var(--border-strong); color: var(--text); }
  .switch-track { position: relative; display: inline-block; width: 28px; height: 16px; border-radius: 999px; background: var(--border-strong); transition: background .16s ease; flex-shrink: 0; }
  .switch-knob { position: absolute; top: 2px; left: 2px; width: 12px; height: 12px; border-radius: 50%; background: #fff; transition: transform .16s ease; box-shadow: 0 1px 2px rgba(0,0,0,.35); }
  .switch-btn.is-on { border-color: rgba(var(--accent-rgb), 0.38); background: var(--ok-soft); color: var(--ok); }
  .switch-btn.is-on .switch-track { background: var(--ok); }
  .switch-btn.is-on .switch-knob { transform: translateX(12px); }

  .auto { height: var(--ctrl-h); display: inline-flex; align-items: center; gap: 6px; padding: 0 10px; border-radius: 8px; background: var(--panel2); border: 1px solid var(--border); font-size: 12px; color: var(--muted); cursor: pointer; user-select: none; transition: border-color .14s ease, color .14s ease; }
  .auto:hover { border-color: var(--border-strong); color: var(--text); }
  .auto:focus-within { outline: 2px solid var(--accent-fg); outline-offset: 2px; }
  .auto input { position: absolute; width: 1px; height: 1px; margin: 0; overflow: hidden; clip: rect(0, 0, 0, 0); pointer-events: none; }
  .live-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--muted); flex-shrink: 0; transition: background .16s ease, box-shadow .16s ease; }
  .auto:has(input:checked) { color: var(--text); border-color: rgba(var(--accent-rgb), 0.36); background: var(--accent-soft); }
  .auto:has(input:checked) .live-dot { background: var(--ok); box-shadow: 0 0 0 3px var(--ok-soft); animation: livePulse 2.4s ease-in-out infinite; }
  @keyframes livePulse { 0%, 100% { box-shadow: 0 0 0 2px var(--ok-soft); } 50% { box-shadow: 0 0 0 5px var(--ok-soft); } }
  main { max-width: 1320px; margin: 0 auto; padding: 18px 22px 56px; display: flex; flex-direction: column; gap: 16px; }
  .view-panel { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
  .tab-hidden { display: none !important; }

  /* Living Duo Pulse Ribbon (Overview Mission Control) */
  .duo-ribbon { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px 18px; padding: 11px 16px; border-radius: 12px; background: var(--panel); border: 1px solid var(--border); position: relative; overflow: hidden; }
  .duo-ribbon::before { content: ""; position: absolute; inset: 0 0 auto; height: 1px; background: linear-gradient(90deg, transparent, rgba(var(--accent-rgb), 0.45), transparent); pointer-events: none; }
  .duo-ribbon-left { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; min-width: 0; }
  .pulse-bars { display: inline-flex; align-items: flex-end; gap: 3px; height: 15px; }
  .pulse-bars i { display: block; width: 2.5px; height: 10px; border-radius: 2px; background: var(--ok); opacity: .85; transform-origin: bottom center; animation: kvRibbon 2.2s ease-in-out infinite; }
  .pulse-bars i:nth-child(2n) { height: 14px; animation-delay: -.4s; }
  .pulse-bars i:nth-child(3n) { height: 8px; animation-delay: -.9s; }
  .pulse-bars i:nth-child(4n) { height: 15px; animation-delay: -1.3s; }
  .pulse-bars.cooling i { background: var(--warn); }
  @keyframes kvRibbon { 0%, 100% { transform: scaleY(.62); opacity: .55; } 50% { transform: scaleY(1); opacity: 1; } }
  .duo-ribbon-status { font-size: 12.5px; font-weight: 600; color: var(--text); display: inline-flex; align-items: center; gap: 8px; }
  .duo-ribbon-sub { font-family: var(--mono); font-size: 11.5px; color: var(--muted); font-variant-numeric: tabular-nums; }
  .duo-workers { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .worker-chip { height: 25px; padding: 0 10px; border-radius: 999px; background: var(--panel2); border: 1px solid var(--border); color: var(--text); font-family: var(--mono); font-size: 11px; font-weight: 500; display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }
  .worker-chip:hover { border-color: rgba(var(--accent-rgb), 0.45); background: var(--accent-soft); color: var(--accent-fg); }
  .worker-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--ok); box-shadow: 0 0 6px rgba(var(--accent-rgb), 0.65); }

  .strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(195px, 1fr)); gap: 12px; }
  .kpi { background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: 15px 16px; min-height: 116px; display: flex; flex-direction: column; justify-content: space-between; gap: 6px; min-width: 0; transition: border-color .16s ease, transform .16s ease; }
  .kpi:hover { border-color: var(--border-strong); }
  .kpi.kpi-hero { border-color: rgba(var(--accent-rgb), 0.24); background: linear-gradient(180deg, rgba(var(--accent-rgb), 0.055), var(--panel) 55%); }
  .kpi .lbl { color: var(--muted); font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .045em; display: inline-flex; align-items: center; gap: 5px; }
  .kpi .val { font-size: 24px; font-weight: 700; line-height: 1.12; font-family: var(--mono); font-variant-numeric: tabular-nums; letter-spacing: -.025em; }
  .kpi .sub { color: var(--muted); font-size: 11.5px; line-height: 1.45; font-variant-numeric: tabular-nums; display: flex; flex-wrap: wrap; align-items: center; gap: 4px 6px; }
  .ok { color: var(--ok); } .warn { color: var(--warn); } .err { color: var(--err); } .acc { color: var(--accent-fg); } .ice { color: var(--ice); }
  .card { background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: 17px 18px; min-width: 0; }
  .card-head { display: flex; justify-content: space-between; align-items: center; gap: 10px 14px; margin-bottom: 12px; flex-wrap: wrap; }
  .card h2 { margin: 0; font-size: 14.5px; font-weight: 650; letter-spacing: -.015em; display: inline-flex; align-items: center; gap: 6px; }
  .card h3 { margin: 16px 0 8px; font-size: 11px; font-weight: 650; color: var(--muted); text-transform: uppercase; letter-spacing: .06em; display: inline-flex; align-items: center; gap: 6px; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(460px, 100%), 1fr)); gap: 16px; }
  .grid-2 > * { min-width: 0; }
  .filters { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 12px; }
  .table-scroll { width: 100%; overflow-x: auto; border-radius: 8px; }
  .table-scroll.tall { max-height: 66vh; overflow-y: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td { text-align: left; padding: 8px 9px; border-bottom: 1px solid var(--border); vertical-align: middle; }
  th { color: var(--muted); font-weight: 600; font-size: 11px; letter-spacing: .035em; white-space: nowrap; }
  .table-scroll thead th { position: sticky; top: 0; background: var(--panel); z-index: 2; box-shadow: inset 0 -1px 0 var(--border); }
  tbody tr:hover { background: var(--hover); }
  tr.row-click { cursor: pointer; }
  tr.row-dim { opacity: .66; transition: opacity .15s ease; }
  tr.row-dim:hover { opacity: 1; }
  td.num, .mono, .num { font-family: var(--mono); font-variant-numeric: tabular-nums; }
  .nowrap { white-space: nowrap; }
  .trunc-cell { max-width: 152px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .msg-cell { max-width: 182px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .pill-group { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 5px 6px; }
  .pill-group.nowrap { flex-wrap: nowrap; }
  .pill { display: inline-flex; align-items: center; padding: 2px 8px; border-radius: 6px; font-size: 10.5px; line-height: 1.38; font-family: var(--mono); border: 1px solid var(--border); background: var(--panel2); color: var(--muted); white-space: nowrap; margin: 2px 4px 2px 0; vertical-align: middle; }
  .pill-group .pill { margin: 0; }
  .st-working { color: var(--ice); border-color: rgba(var(--ice-rgb), 0.36); background: var(--ice-soft); }
  .st-completed, .st-ok, .st-ready { color: var(--ok); border-color: rgba(var(--accent-rgb), 0.36); background: var(--ok-soft); }
  .st-needs_input, .st-escalated, .st-partial_timeout, .st-unbound, .st-unmetered, .st-needs_login, .st-deprecated, .st-quota_cooldown, .st-blocked, .st-guardrail { color: var(--warn); border-color: rgba(var(--warn-rgb), 0.34); background: var(--warn-soft); }
  .st-failed, .st-interrupted, .st-stopped, .st-timeout, .st-missing, .st-stall_detected, .st-stall_escalated, .st-hash_mismatch, .st-yanked, .st-quarantined, .st-runtime_missing, .st-error, .st-config_error, .st-read_only_violation, .st-max_rounds_exceeded, .st-circuit_breaker_tripped { color: var(--err); border-color: rgba(var(--err-rgb), 0.36); background: var(--err-soft); }
  .st-disabled { color: var(--muted); border-color: var(--border); background: transparent; }

  /* Plugins color-coded category glyphs (matches agentoffload.dev/plugins/) */
  .plug-id-wrap { display: flex; align-items: center; gap: 10px; min-width: 0; }
  .plug-glyph { width: 30px; height: 30px; border-radius: 8px; border: 1px solid rgba(var(--accent-rgb), 0.3); background: var(--accent-soft); color: var(--accent-fg); display: inline-flex; align-items: center; justify-content: center; font-family: var(--mono); font-size: 10.5px; font-weight: 700; flex: 0 0 auto; }
  .plug-glyph[data-g="PA"] { border-color: rgba(var(--err-rgb), 0.35); background: var(--err-soft); color: var(--err); }
  .plug-glyph[data-g="CLI"] { border-color: rgba(var(--ice-rgb), 0.35); background: var(--ice-soft); color: var(--ice); }
  .plug-glyph[data-g="BR"] { border-color: rgba(167, 139, 250, 0.35); background: var(--violet-soft); color: var(--violet); }
  .plug-glyph[data-g="PK"], .plug-glyph[data-g="HS"] { border-color: rgba(var(--warn-rgb), 0.35); background: var(--warn-soft); color: var(--warn); }
  .ext-empty-strip { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; padding: 9px 13px; border-radius: 8px; border: 1px dashed var(--border-strong); background: var(--panel2); color: var(--muted); font-size: 12px; margin-bottom: 12px; }

  .chain-flow { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 5px 5px; }
  .chain-arrow { color: var(--muted); font-family: var(--mono); font-size: 11px; }
  .pager { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--border); font-size: 12px; color: var(--muted); }
  .pager-controls { display: inline-flex; align-items: center; gap: 8px; }
  .alert-strip { background: var(--warn-soft); border: 1px solid rgba(var(--warn-rgb), 0.42); border-radius: 10px; padding: 12px 15px; display: flex; flex-direction: column; gap: 10px; }
  .alert-head { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
  .plugin-banner { padding: 9px 12px; border-radius: 8px; border: 1px solid var(--border); background: var(--panel2); color: var(--muted); font-size: 12px; margin-bottom: 12px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
  .inline-code { font-family: var(--mono); font-size: 11px; padding: 1px 6px; border-radius: 5px; background: var(--panel3); border: 1px solid var(--border); color: var(--text); }
  .preset-confirm { padding: 9px 12px; border-radius: 8px; border: 1px solid rgba(var(--warn-rgb), 0.48); background: var(--warn-soft); color: var(--text); font-size: 12px; margin-bottom: 12px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
  .plugin-err { color: var(--err); font-size: 12px; margin-bottom: 8px; }
  .ext-link { height: var(--ctrl-h); display: inline-flex; align-items: center; color: var(--accent-fg); text-decoration: none; font-size: 12px; font-weight: 500; padding: 0 12px; border: 1px solid rgba(var(--accent-rgb), 0.36); border-radius: 8px; background: var(--accent-soft); white-space: nowrap; transition: border-color .14s ease, background .14s ease; }
  .ext-link:hover { border-color: var(--accent); }

  /* Pure CSS distortion-free Progress Bars (zero stretched SVG!) */
  .bar-track { width: 100%; max-width: 240px; height: 6px; border-radius: 999px; background: var(--panel2); overflow: hidden; }
  .bar-track .bar-fill { height: 100%; border-radius: 999px; transition: width .25s ease; }
  .bar-fill.accent { background: var(--accent); }
  .bar-fill.ice { background: var(--ice); }
  .bar-fill.ok { background: var(--ok); }
  .bar-fill.err { background: var(--err); }
  .bar-fill.warn { background: var(--warn); }
  .funnel-meta { font-size: 11px; color: var(--muted); font-family: var(--mono); font-variant-numeric: tabular-nums; margin-top: 5px; }
  .bar-wrap { background: var(--panel2); border-radius: 999px; height: 6px; overflow: hidden; margin-top: 4px; }
  .bar-wrap .bar-fill { height: 100%; border-radius: 999px; background: var(--accent); transition: width .25s ease; }

  .pool-grid { display: flex; flex-direction: column; gap: 10px; margin-top: 8px; }
  .pool-card { background: var(--panel2); border: 1px solid var(--border); border-radius: 9px; padding: 10px 12px; min-width: 0; }
  .pool-card-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 6px; }
  .pool-title { font-family: var(--mono); font-size: 11.5px; font-weight: 600; color: var(--text); }
  .summary-list { display: flex; flex-wrap: wrap; gap: 8px 16px; padding: 10px 12px; border-radius: 9px; background: var(--panel2); border: 1px solid var(--border); font-size: 12px; margin-bottom: 10px; }
  details.raw-details { margin-top: 10px; }
  details.raw-details summary { cursor: pointer; font-size: 11.5px; color: var(--muted); user-select: none; }
  details.raw-details summary:hover { color: var(--text); }
  .code-box { border: 1px solid var(--border); border-radius: 9px; background: var(--panel2); overflow: hidden; margin-top: 8px; }
  .code-box-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 6px 10px; border-bottom: 1px solid var(--border); background: var(--panel3); font-size: 11px; color: var(--muted); }
  .code-box pre { border: none; border-radius: 0; margin: 0; background: transparent; }
  pre { background: var(--panel2); border: 1px solid var(--border); border-radius: 8px; padding: 10px; overflow: auto; max-width: 100%; max-height: 320px; font-family: var(--mono); font-size: 11.5px; white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; margin: 8px 0 0; font-variant-numeric: tabular-nums; }
  .upd-policy { background: var(--panel2); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; margin-bottom: 14px; display: flex; flex-direction: column; gap: 10px; }
  .upd-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
  .upd-msg { font-size: 11.5px; color: var(--muted); overflow-wrap: anywhere; }
  .turn-bars { display: flex; gap: 3px; align-items: flex-end; height: 48px; margin: 10px 0; }
  .tbar { background: var(--ice); min-width: 12px; border-radius: 3px 3px 0 0; }
  .muted { color: var(--muted); }
  .empty { color: var(--muted); padding: 20px 0; text-align: center; }
  .hints { display: flex; gap: 16px; color: var(--muted); font-size: 11px; flex-wrap: wrap; }
  .drawer-backdrop { position: fixed; inset: 0; background: rgba(0,0,0,.52); backdrop-filter: blur(3px); opacity: 0; pointer-events: none; transition: opacity .18s ease; z-index: 40; }
  .drawer-backdrop.open { opacity: 1; pointer-events: auto; }
  .drawer { position: fixed; top: 0; right: 0; height: 100vh; width: min(600px, 94vw); background: var(--panel); border-left: 1px solid var(--border-strong); box-shadow: var(--shadow); transform: translateX(102%); visibility: hidden; pointer-events: none; transition: transform .22s cubic-bezier(.2,.8,.2,1), visibility 0s linear .22s; z-index: 50; display: flex; flex-direction: column; }
  .drawer.open { transform: translateX(0); visibility: visible; pointer-events: auto; transition: transform .22s cubic-bezier(.2,.8,.2,1), visibility 0s linear 0s; }
  .drawer-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 14px 18px; border-bottom: 1px solid var(--border); }
  .drawer-head h2 { margin: 0; font-size: 14px; font-weight: 600; }
  .drawer-body { padding: 14px 18px 40px; overflow: auto; }
  .drawer-sub { font-size: 11px; text-transform: uppercase; letter-spacing: .05em; margin-bottom: 8px; }
  .kv-list { display: flex; flex-direction: column; }
  .kv { display: grid; grid-template-columns: 150px 1fr; gap: 10px; padding: 6px 0; border-bottom: 1px solid var(--border); }
  .kv .k { color: var(--muted); font-size: 11px; }
  .kv .v { font-family: var(--mono); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; word-break: break-word; }
  .guard-block { border: 1px solid rgba(var(--warn-rgb), 0.45); border-radius: 8px; padding: 10px 12px; margin: 4px 0 14px; background: var(--warn-soft); }
  .guard-title { font-size: 11px; text-transform: uppercase; letter-spacing: .05em; color: var(--warn); margin-bottom: 4px; font-weight: 600; }
  .guard-msg { font-family: var(--mono); font-size: 12px; white-space: pre-wrap; }
  .pause-list { display: flex; flex-direction: column; gap: 10px; margin-bottom: 12px; }
  .pause-card { border: 1px solid rgba(var(--warn-rgb), 0.45); background: var(--warn-soft); border-radius: 10px; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
  .pause-card.expired { border-color: rgba(var(--err-rgb), 0.45); background: var(--err-soft); opacity: .88; }
  .pause-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
  .pause-kind { font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em; padding: 2px 8px; border-radius: 999px; border: 1px solid rgba(var(--warn-rgb), 0.45); color: var(--warn); }
  .pause-expiry { font-family: var(--mono); font-size: 11px; color: var(--warn); }
  .pause-expiry.expired { color: var(--err); font-weight: 600; }
  .pause-prompt { font-size: 13px; line-height: 1.45; white-space: pre-wrap; word-break: break-word; }
  .pause-choices { display: flex; flex-wrap: wrap; gap: 6px; }
  .choice-chip { height: 28px; font-size: 12px; padding: 0 10px; border-radius: 999px; border: 1px solid var(--border); background: var(--panel2); cursor: pointer; }
  .choice-chip.active { border-color: var(--accent); color: var(--accent-fg); background: var(--accent-soft); }
  .pause-cmd-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .pause-cmd { font-family: var(--mono); font-size: 11.5px; background: var(--panel2); border: 1px solid var(--border); border-radius: 7px; padding: 6px 10px; word-break: break-all; flex: 1 1 260px; }
  .pause-warn { font-size: 11.5px; color: var(--warn); }
  .pause-note { font-size: 11.5px; color: var(--muted); }
  .toast { position: fixed; right: 20px; bottom: 20px; z-index: 80; max-width: 360px; padding: 10px 14px; border-radius: 10px; background: var(--panel); color: var(--text); border: 1px solid var(--border-strong); box-shadow: var(--shadow); font-size: 12.5px; opacity: 0; transform: translateY(10px); pointer-events: none; transition: opacity .18s ease, transform .18s ease; }
  .toast.show { opacity: 1; transform: translateY(0); }
  .toast.ok { border-color: var(--ok); }
  .toast.err { border-color: var(--err); }
  /* v2.9 Control Plane Components */
  .action-list { display: flex; flex-direction: column; gap: 8px; }
  .action-item { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 8px 12px; border-radius: 8px; background: var(--panel2); border: 1px solid var(--border); font-size: 12.5px; }
  .action-item.warn { border-color: rgba(245, 158, 11, 0.45); background: var(--warn-soft); }
  .action-item.err { border-color: rgba(239, 68, 68, 0.45); background: var(--err-soft); }
  .onboard-card { border: 1px solid rgba(var(--accent-rgb), 0.36); background: linear-gradient(135deg, var(--accent-soft), var(--panel)); border-radius: 12px; padding: 16px 18px; margin-bottom: 14px; display: flex; flex-direction: column; gap: 10px; }
  .onboard-steps { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 8px; }
  .onboard-step { padding: 8px 10px; border-radius: 8px; background: var(--panel); border: 1px solid var(--border); font-size: 12px; color: var(--text); }
  .pool-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 12px; margin-bottom: 14px; }
  .pool-editor { border: 1px solid var(--border); border-radius: 10px; background: var(--panel2); padding: 12px; display: flex; flex-direction: column; gap: 8px; }
  .pool-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px; padding: 8px 10px; border-radius: 8px; background: var(--panel); border: 1px solid var(--border); }
  .pool-row.primary { border-color: rgba(var(--accent-rgb), 0.45); }
  .pool-row-main { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; min-width: 0; flex: 1 1 160px; }
  .pool-row-acts { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; }
  .pool-add-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 2px; }
  .pool-select { flex: 1 1 180px; min-width: 0; height: var(--ctrl-h); background: var(--panel); color: var(--text); border: 1px solid var(--border); border-radius: 7px; padding: 0 10px; font-family: var(--mono); font-size: 12px; }
  .smoke-chip { font-family: var(--mono); font-size: 11px; padding: 2px 7px; border-radius: 999px; border: 1px solid var(--border); }
  .smoke-chip.ok { border-color: var(--ok); color: var(--ok); }
  .smoke-chip.err { border-color: var(--err); color: var(--err); }
  .score-bar-wrap { display: flex; align-items: center; gap: 8px; min-width: 110px; }
  .band-trusted { border-color: var(--ok); color: var(--ok); background: rgba(74, 216, 168, 0.12); }
  .band-standard { border-color: var(--border-strong); color: var(--text); }
  .band-degraded { border-color: var(--err); color: var(--err); background: var(--err-soft); }
  .fb-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 10px 12px; margin-bottom: 12px; border-radius: 8px; border: 1px solid var(--border-strong); background: var(--panel2); }
  .fb-btn { display: inline-flex; align-items: center; gap: 5px; height: var(--ctrl-h); padding: 0 12px; border-radius: 8px; border: 1px solid var(--border); background: var(--panel); color: var(--text); font-size: 12px; font-weight: 500; cursor: pointer; touch-action: manipulation; }
  .fb-btn:hover { border-color: var(--accent); }
  .fb-btn.voted-up { border-color: var(--ok); color: var(--ok); background: rgba(74, 216, 168, 0.14); font-weight: 600; }
  .fb-btn.voted-down { border-color: var(--err); color: var(--err); background: var(--err-soft); font-weight: 600; }
  .rg-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 10px; }
  .rg-card { border: 1px solid var(--border); border-radius: 10px; background: var(--panel2); padding: 10px 12px; display: flex; flex-direction: column; gap: 6px; }
  button, a, select, input { touch-action: manipulation; }
  /* Mobile fixed bottom nav (hidden on desktop >= 641px) */
  .mobile-nav { display: none; }
  @media (max-width: 1023px) {
    .grid-2 { grid-template-columns: 1fr; }
  }
  @media (max-width: 820px) {
    header { position: static; padding: 10px 14px; }
    main { padding: 14px 14px 48px; }
    .tab-nav { height: auto; }
    .kv { grid-template-columns: 1fr; gap: 2px; }
  }
  @media (max-width: 640px) {
    header { position: sticky; top: 0; z-index: 30; padding: 8px 12px; min-height: 48px; gap: 8px; }
    header .tab-nav, header .ver-badge, header .auto, .hints { display: none !important; }
    header .brand { gap: 6px; }
    header .controls { gap: 5px; }
    main { padding: 10px 10px calc(76px + env(safe-area-inset-bottom, 0px)); }
    .strip { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
    .kpi { padding: 10px 11px; }
    .kpi .val { font-size: 20px; }
    .card { padding: 12px; }
    .pool-grid, .rg-grid { grid-template-columns: 1fr; }
    .seg-group { height: auto; }
    .pool-row-main .mono { overflow-wrap: anywhere; word-break: break-word; }
    button, .seg-btn, .chip-btn, .fb-btn, .btn-sm, .ao-select-trigger, .pool-select { min-height: 40px; }
    .tip-btn { width: 20px; height: 20px; min-height: 20px; font-size: 11px; flex-shrink: 0; }
    input[type="search"], input[type="text"], select { font-size: 16px; min-height: 42px; }
    /* Bottom-sheet drawer on mobile & narrow IDE panes */
    .drawer { top: auto; left: 0; right: 0; bottom: 0; width: 100%; max-width: 100vw; height: auto; max-height: 86dvh; border-left: none; border-top: 1px solid var(--border-strong); border-radius: 16px 16px 0 0; transform: translateY(104%); padding-bottom: env(safe-area-inset-bottom, 0px); }
    .drawer.open { transform: translateY(0); }
    .toast { left: 12px; right: 12px; bottom: calc(68px + env(safe-area-inset-bottom, 0px)); max-width: none; }
    /* Fixed 5-Tab Bottom Bar */
    .mobile-nav { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); position: fixed; left: 0; right: 0; bottom: 0; z-index: 45; background: var(--panel); border-top: 1px solid var(--border-strong); padding: 4px 4px calc(4px + env(safe-area-inset-bottom, 0px)); backdrop-filter: blur(16px); -webkit-backdrop-filter: blur(16px); }
    .mobile-nav-btn { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 2px; min-height: 48px; padding: 4px 2px; border: none; border-radius: 8px; background: transparent; color: var(--muted); font-size: 10.5px; font-weight: 500; position: relative; }
    .mobile-nav-btn svg { width: 18px; height: 18px; }
    .mobile-nav-btn.active { color: var(--accent-fg); background: var(--accent-soft); font-weight: 600; }
    .mobile-nav-btn .tab-count { position: absolute; top: 3px; right: 12%; }
    /* Responsive Table -> Stacked Cards on <640px */
    .table-scroll { overflow-x: visible; }
    table.mobile-cards thead { display: none; }
    table.mobile-cards, table.mobile-cards tbody, table.mobile-cards tr, table.mobile-cards td { display: block; width: 100%; }
    table.mobile-cards tr { border: 1px solid var(--border); border-radius: 10px; background: var(--panel2); padding: 8px 10px; margin-bottom: 8px; }
    table.mobile-cards td { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 4px 0; border-bottom: 1px dashed var(--border); text-align: right; white-space: normal; }
    table.mobile-cards td:last-child { border-bottom: none; }
    table.mobile-cards td::before { content: attr(data-label); color: var(--muted); font-size: 11px; font-family: var(--sans); font-weight: 500; text-align: left; flex: 0 0 auto; }
  }
  @media (prefers-reduced-motion: reduce) {
    .ao-mark .mini-o, .pulse-bars i, .live-dot { animation: none !important; }
  }
</style>
</head>
<body>
<div id="drawer-backdrop" class="drawer-backdrop" data-act="close-drawer"></div>
<aside id="detail-drawer" class="drawer" role="dialog" aria-modal="false" aria-labelledby="drawer-title" aria-hidden="true">
  <div class="drawer-head">
    <h2 id="drawer-title" data-i18n="drawer.title">Details</h2>
    <button id="drawer-close" class="btn-sm" type="button" data-i18n-title="drawer.close" aria-label="Close" data-act="close-drawer">✕</button>
  </div>
  <div class="drawer-body" id="drawer-body"></div>
</aside>
<div id="ao-tooltip" class="ao-tooltip" role="tooltip" aria-hidden="true"></div>
<div id="ao-toast" class="toast" role="status" aria-live="polite"></div>

<header>
  <div class="brand">
    <span class="brand-title"><span class="ao-mark" aria-hidden="true"><svg viewBox="0 0 92 52" width="42" height="24"><defs><radialGradient id="uiNavA" cx="32%" cy="22%" r="76%"><stop offset="0%" stop-color="#FFFFFF"/><stop offset="56%" stop-color="#F2EFE8"/><stop offset="100%" stop-color="#C8C2B4"/></radialGradient><radialGradient id="uiNavO" cx="32%" cy="24%" r="74%"><stop offset="0%" stop-color="#FFABB9"/><stop offset="36%" stop-color="#FF4769"/><stop offset="100%" stop-color="#9A0B26"/></radialGradient></defs><path class="paper-safe-a" d="M36 10 C39.6 10, 42 12.4, 42 16 L42 39.5 C42 42.8, 39.4 45.2, 35.8 45.2 C32.6 45.2, 30.2 43.2, 29.8 40.4 C26.8 43.8, 22.3 45.8, 17 45.8 C7.5 45.8, 0.5 38.6, 0.5 28.6 C0.5 18.6, 7.6 11.2, 17.4 11.2 C22.4 11.2, 26.8 13.2, 29.8 16.4 L29.8 15.8 C29.8 12.5, 32.4 10, 36 10 Z" fill="url(#uiNavA)"/><rect x="12.2" y="23.8" width="4" height="8.2" rx="2" fill="#171923"/><rect x="21.2" y="23.8" width="4" height="8.2" rx="2" fill="#171923"/><circle cx="13.5" cy="26" r="1.3" fill="#FFFFFF"/><circle cx="22.5" cy="26" r="1.3" fill="#FFFFFF"/><g class="mini-o"><path d="M68 11.5 C69.2 6.5, 72.8 3.6, 76.8 1.8 C74.6 6, 75.5 7.5, 78.6 7.2 C75.2 10.2, 72.2 12, 70.6 13.8 Z" fill="#FDE047"/><circle cx="69.5" cy="29.5" r="17.2" fill="url(#uiNavO)"/><ellipse cx="63" cy="19.6" rx="6.6" ry="3.5" transform="rotate(-26 63 19.6)" fill="#FFFFFF" opacity="0.52"/><rect x="62" y="24.6" width="4.2" height="8.6" rx="2.1" fill="#180D14"/><rect x="72" y="24.6" width="4.2" height="8.6" rx="2.1" fill="#180D14"/><circle class="ao-dot" cx="63.4" cy="26.8" r="1.35"/><circle class="ao-dot" cx="73.4" cy="26.8" r="1.35"/></g></svg></span><span data-i18n="app.title">agent-offload</span></span>
    <span class="badge ver-badge" data-i18n="app.badge">local-only</span>
    <span class="badge" id="updateBadge" style="display:none;border-color:var(--warn);color:var(--warn);"></span>
    <nav class="tab-nav" role="tablist" aria-label="Dashboard sections">
      <button id="tab-btn-overview" class="tab-btn active" type="button" role="tab" aria-selected="true" data-act="set-tab" data-tab="overview" data-i18n="nav.overview">Overview</button>
      <button id="tab-btn-models" class="tab-btn" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="models"><span data-i18n="nav.models">Models</span><span id="modelsAlertBadge" class="tab-count" style="display:none;">0</span></button>
      <button id="tab-btn-activity" class="tab-btn" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="activity"><span data-i18n="nav.activity">Activity</span><span id="activityLiveBadge" class="tab-count" style="display:none;">0</span></button>
      <button id="tab-btn-plugins" class="tab-btn" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="plugins" data-i18n="nav.plugins">Plugins</button>
      <button id="tab-btn-system" class="tab-btn" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="system" data-i18n="nav.system">System</button>
    </nav>
  </div>
  <div class="controls">
    <div id="winControls" class="seg-group">
      <button class="seg-btn" type="button" data-win="today" data-act="set-win" data-i18n="header.today">Today</button>
      <button class="seg-btn" type="button" data-win="7d" data-act="set-win" data-i18n="header.7d">7d</button>
      <button class="seg-btn active" type="button" data-win="all" data-act="set-win" data-i18n="header.all">All</button>
    </div>
    <label class="auto"><input type="checkbox" id="autoPoll" checked /><span class="live-dot" aria-hidden="true"></span><span data-i18n="header.auto">Live 3s</span></label>
    <button type="button" data-act="refresh" data-i18n="header.refresh">Refresh</button>
    <button id="theme-toggle" type="button" data-act="toggle-theme" data-i18n-title="header.theme">☾</button>
    <button id="lang-toggle" type="button" data-act="toggle-lang" data-i18n-title="header.lang">中文 / EN</button>
  </div>
</header>

<main>
  <!-- TAB 1: OVERVIEW -->
  <div id="tab-overview" class="view-panel">
    <div id="duoPulseRibbon" class="duo-ribbon"></div>
    <div id="onboardingSlot" class="tab-hidden"></div>
    <div id="overviewAlertSlot" class="tab-hidden"></div>
    <section class="strip" id="kpiStrip"></section>

    <section class="card" id="funnelCard">
      <div class="card-head">
        <h2><span data-i18n="funnel.title">Usage by Scene</span><button type="button" class="tip-btn" data-tip-key="tip.funnel" aria-label="Help">?</button></h2>
        <span class="muted mono num" id="funnelCount"></span>
      </div>
      <div id="funnelBody" class="table-scroll"></div>
    </section>

    <section class="card" id="breakdownCard">
      <div class="card-head">
        <div class="controls">
          <h2 data-i18n="breakdown.title">Performance Breakdown</h2>
          <div class="seg-group" role="tablist">
            <button id="bd-model-btn" class="seg-btn active" type="button" data-act="set-breakdown" data-mode="model" data-i18n="breakdown.byModel">By Model</button>
            <button id="bd-repo-btn" class="seg-btn" type="button" data-act="set-breakdown" data-mode="repo" data-i18n="breakdown.byRepo">By Repo</button>
          </div>
        </div>
        <span class="muted mono num" id="breakdownCount"></span>
      </div>
      <div id="breakdownBody" class="table-scroll"></div>
    </section>

    <section class="card" id="recentCard">
      <div class="card-head">
        <h2 data-i18n="overview.recentTitle">Recent Activity</h2>
        <button id="recentViewAllBtn" type="button" class="link-btn" data-act="goto-activity" data-i18n="overview.viewAll">View all</button>
      </div>
      <div id="recentBody" class="table-scroll"></div>
    </section>
  </div>

  <!-- TAB 2: MODELS & ROUTING CONTROL -->
  <div id="tab-models" class="view-panel tab-hidden">
    <section class="card">
      <div class="card-head">
        <h2 data-i18n="models.title">Models &amp; Routing Control</h2>
        <div class="controls">
          <span class="muted" style="font-size:12px;" data-i18n="models.demotionLabel">Quality Demotion</span>
          <div id="demotionSeg" class="seg-group">
            <button class="seg-btn" type="button" data-act="set-demotion" data-mode="warn" data-i18n="models.demotionWarn">Warn Only</button>
            <button class="seg-btn" type="button" data-act="set-demotion" data-mode="auto_same_tier" data-i18n="models.demotionAuto">Auto Same-Tier</button>
          </div>
          <button id="scanModelsBtn" type="button" data-act="scan-models" data-i18n="models.scanBtn">Scan Installed Models</button>
        </div>
      </div>
      <h3 data-i18n="models.poolsTitle">Role Pools (Primary → Backup)</h3>
      <div class="muted" style="font-size:12px;margin-bottom:10px;" data-i18n="models.poolsHint">Set primary, reorder fallback priority, add discovered cheap models, or run a 2s smoke check.</div>
      <div id="rolePoolsEditor" class="pool-grid"></div>
    </section>

    <section class="card">
      <div class="card-head">
        <div class="controls">
          <h2 data-i18n="models.scorecardTitle">Empirical Model Scorecard</h2>
          <div id="scoreFilterChips" class="chip-bar">
            <button class="chip-btn active" type="button" data-act="set-score-filter" data-sfilter="all" data-i18n="models.scoreFilterAll">All</button>
            <button class="chip-btn" type="button" data-act="set-score-filter" data-sfilter="degraded" data-i18n="models.scoreFilterDegraded">Degraded</button>
            <button class="chip-btn" type="button" data-act="set-score-filter" data-sfilter="trusted" data-i18n="models.scoreFilterTrusted">Trusted</button>
            <button class="chip-btn" type="button" data-act="set-score-filter" data-sfilter="blocked" data-i18n="models.scoreFilterBlocked">Blocked</button>
          </div>
        </div>
        <button id="resetAllScoresBtn" class="danger btn-sm" type="button" data-act="reset-all-scores" data-i18n="models.resetAllScores">Reset All Scores</button>
      </div>
      <div id="scorecardBody" class="table-scroll"></div>
    </section>

    <section class="card">
      <div class="card-head">
        <h2 data-i18n="models.routeGroupsTitle">Route Groups (Model Gateways)</h2>
        <span class="muted mono num" id="routeGroupsCount"></span>
      </div>
      <div id="routeGroupsBody"></div>
    </section>
  </div>

  <!-- TAB 2: ACTIVITY (EVENTS / CHAINS / ASYNC JOBS) -->
  <section id="tab-activity" class="card view-panel tab-hidden">
    <div class="card-head">
      <div class="controls">
        <h2 data-i18n="audit.title">Activity &amp; Traces</h2>
        <div class="seg-group" role="tablist">
          <button id="view-events" class="seg-btn active" type="button" data-act="set-timeline" data-mode="events" data-i18n="audit.viewEvents">Events</button>
          <button id="view-chains" class="seg-btn" type="button" data-act="set-timeline" data-mode="chains"><span data-i18n="audit.viewChains">Task Chains</span></button>
          <button id="view-jobs" class="seg-btn" type="button" data-act="set-timeline" data-mode="jobs"><span data-i18n="audit.viewJobs">Async Jobs</span> <span id="jobCount" class="mono muted"></span></button>
        </div>
        <button type="button" class="tip-btn" data-tip-key="tip.chains" aria-label="Task chains info">?</button>
      </div>
    </div>

    <div id="eventsFilterBar" class="filters">
      <span class="search-wrap">
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="7" cy="7" r="4.8"/><path d="M10.7 10.7L14 14" stroke-linecap="round"/></svg>
        <input id="filter-search" type="search" data-i18n-placeholder="filters.searchPlaceholder" placeholder="Search events…" />
      </span>
      <!-- Accessible synced native selects (hidden visually) + custom popover menu triggers -->
      <select id="fRepo" class="sr-only" tabindex="-1"><option value="" data-i18n="filters.allRepos">All repos</option></select>
      <select id="fScene" class="sr-only" tabindex="-1"><option value="" data-i18n="filters.allScenes">All scenes</option></select>
      <select id="fBackend" class="sr-only" tabindex="-1"><option value="" data-i18n="filters.allBackends">All backends</option></select>
      <select id="fOutcome" class="sr-only" tabindex="-1"><option value="" data-i18n="filters.allOutcomes">All outcomes</option></select>
      <select id="trace-picker" class="sr-only" tabindex="-1" data-i18n-title="audit.tracePicker"></select>
      <div id="customFilterMenus" class="controls"></div>
      <button type="button" class="ghost" data-act="reset-filters" data-i18n="filters.reset">Reset</button>
    </div>

    <div id="jobsFilterBar" class="filters tab-hidden">
      <span class="search-wrap">
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="7" cy="7" r="4.8"/><path d="M10.7 10.7L14 14" stroke-linecap="round"/></svg>
        <input id="jobs-search" type="search" data-i18n-placeholder="jobs.searchPlaceholder" placeholder="Search jobs…" />
      </span>
      <div class="chip-bar">
        <button class="chip-btn active" type="button" data-act="set-job-filter" data-jfilter="all" data-i18n="jobs.filterAll">All</button>
        <button class="chip-btn" type="button" data-act="set-job-filter" data-jfilter="active" data-i18n="jobs.filterActive">Active &amp; Needs Input</button>
        <button class="chip-btn" type="button" data-act="set-job-filter" data-jfilter="completed" data-i18n="jobs.filterCompleted">Completed</button>
        <button class="chip-btn" type="button" data-act="set-job-filter" data-jfilter="failed" data-i18n="jobs.filterFailed">Failed &amp; Stopped</button>
      </div>
    </div>

    <div id="jobsPauseList" class="pause-list tab-hidden"></div>
    <div id="eventsBody" class="table-scroll tall"></div>
    <div id="jobsBody" class="table-scroll tall tab-hidden"></div>
    <div id="activityPager" class="pager tab-hidden"></div>
  </section>

  <!-- TAB 3: PLUGINS CENTER & SCENES -->
  <section id="tab-plugins" class="card view-panel tab-hidden">
    <div class="card-head">
      <div class="controls">
        <h2 data-i18n="plugins.title">Plugins Center (Local-Only)</h2>
        <div class="seg-group" role="tablist">
          <button id="sub-plugins-btn" class="seg-btn active" type="button" data-act="set-plugins-sub" data-sub="plugins" data-i18n="plugins.subPlugins">Plugins</button>
          <button id="sub-scenes-btn" class="seg-btn" type="button" data-act="set-plugins-sub" data-sub="scenes"><span data-i18n="plugins.subScenes">Scenes</span> <span id="scenesSubCount" class="mono muted"></span></button>
        </div>
      </div>
      <div id="pluginsHeadControls" class="controls">
        <span class="with-tip muted" style="font-size:12px;">
          <span data-i18n="plugins.preset">Built-in Preset</span>
          <button type="button" class="tip-btn" data-tip-key="tip.preset" aria-label="Preset help">?</button>
        </span>
        <select id="pluginPreset" class="sr-only" tabindex="-1">
          <option value="essentials" data-i18n="plugins.preset.essentials">Essentials</option>
          <option value="minimal" data-i18n="plugins.preset.minimal">Minimal</option>
          <option value="all" data-i18n="plugins.preset.all">All</option>
        </select>
        <div id="presetSeg" class="seg-group">
          <button class="seg-btn" type="button" data-act="pick-preset" data-preset="essentials" data-i18n="plugins.preset.essentials">Essentials</button>
          <button class="seg-btn" type="button" data-act="pick-preset" data-preset="minimal" data-i18n="plugins.preset.minimal">Minimal</button>
          <button class="seg-btn" type="button" data-act="pick-preset" data-preset="all" data-i18n="plugins.preset.all">All</button>
        </div>
        <button type="button" data-act="open-cli-guide" data-i18n="plugins.cliGuide">Install via CLI</button>
        <a class="ext-link" href="https://agentoffload.dev/plugins/" target="_blank" rel="noopener noreferrer" data-i18n="plugins.browse">Browse Marketplace ↗</a>
      </div>
    </div>
    <div id="pluginsWrap">
    <div id="presetConfirmBar" class="preset-confirm tab-hidden"></div>
    <div class="filters">
      <span class="search-wrap">
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="7" cy="7" r="4.8"/><path d="M10.7 10.7L14 14" stroke-linecap="round"/></svg>
        <input id="plugins-search" type="search" data-i18n-placeholder="plugins.searchPlaceholder" placeholder="Search plugins…" />
      </span>
      <div id="pluginKindChips" class="chip-bar" role="group" aria-label="Plugin categories"></div>
    </div>
    <div id="pluginsBanner" class="plugin-banner"></div>
    <div id="pluginsError" class="plugin-err" style="display:none;"></div>
    <div id="pluginsBody"></div>
    <div id="pluginsPager" class="pager tab-hidden"></div>
    </div>
    <div id="scenesBody" class="table-scroll tab-hidden"></div>
  </section>

  <!-- TAB 4: SYSTEM & HOST SETUP -->
  <div id="tab-system" class="view-panel tab-hidden">
    <section class="grid-2">
      <div class="card">
        <div class="card-head">
          <h2><span data-i18n="backends.title">Backends &amp; Model Pools</span><button type="button" class="tip-btn" data-tip-key="tip.pools" aria-label="Model pools help">?</button></h2>
        </div>
        <div id="backendsBody"></div>
      </div>
      <div class="card">
        <div class="card-head">
          <h2><span data-i18n="guard.title">Safety, Updates &amp; Host Setup</span><button type="button" class="tip-btn" data-tip-key="tip.guardrails" aria-label="Safety help">?</button></h2>
        </div>
        <div id="uiServiceBody"></div>
        <div id="updatePolicyBody"></div>
        <h3 data-i18n="guard.sectionGuardrails">Safety State &amp; Resets</h3>
        <div class="controls" style="margin-bottom:10px;">
          <button class="danger" type="button" data-act="reset-guardrail" data-target="breaker" data-i18n="guard.resetBreaker">Reset Breaker</button>
          <button class="danger" type="button" data-act="reset-guardrail" data-target="rounds" data-i18n="guard.resetRounds">Reset Rounds</button>
          <button class="danger" type="button" data-act="reset-guardrail" data-target="budget" data-i18n="guard.resetBudget">Reset Today Budget</button>
        </div>
        <div id="guardrailsBody"></div>
        <h3 data-i18n="guard.snippets">Host MCP &amp; Hook Snippets</h3>
        <div id="snippetsBody"></div>
      </div>
    </section>
  </div>

  <footer class="hints">
    <span data-i18n="hint.slash">Press / to search</span>
    <span data-i18n="hint.esc">Press Esc to close</span>
  </footer>
</main>

<nav id="mobileBottomNav" class="mobile-nav" role="tablist" aria-label="Mobile navigation">
  <button class="mobile-nav-btn active" type="button" role="tab" aria-selected="true" data-act="set-tab" data-tab="overview">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><rect x="3" y="3" width="8" height="8" rx="2"/><rect x="13" y="3" width="8" height="5" rx="2"/><rect x="13" y="10" width="8" height="11" rx="2"/><rect x="3" y="13" width="8" height="8" rx="2"/></svg>
    <span data-i18n="nav.short.overview">Home</span>
  </button>
  <button class="mobile-nav-btn" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="models">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><circle cx="6" cy="6" r="3"/><circle cx="18" cy="6" r="3"/><circle cx="12" cy="18" r="3"/><path d="M8.5 7.5L11 15M15.5 7.5L13 15"/></svg>
    <span data-i18n="nav.short.models">Models</span>
    <span id="mobileModelsAlertBadge" class="tab-count" style="display:none;">0</span>
  </button>
  <button class="mobile-nav-btn" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="activity">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M3 12h4l3-7 4 14 3-7h4" stroke-linecap="round" stroke-linejoin="round"/></svg>
    <span data-i18n="nav.short.activity">Logs</span>
    <span id="mobileActivityLiveBadge" class="tab-count" style="display:none;">0</span>
  </button>
  <button class="mobile-nav-btn" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="plugins">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M12 2l8 4.5v11L12 22l-8-4.5v-11L12 2z"/></svg>
    <span data-i18n="nav.short.plugins">Plugins</span>
  </button>
  <button class="mobile-nav-btn" type="button" role="tab" aria-selected="false" data-act="set-tab" data-tab="system">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M2 12h3M19 12h3M4.9 19.1L7 17M17 7l2.1-2.1"/></svg>
    <span data-i18n="nav.short.system">System</span>
  </button>
</nav>
<script type="application/json" id="ao-i18n">__I18N_JSON__</script>
<script nonce="__CSP_NONCE__">
const I18N = JSON.parse(document.getElementById('ao-i18n').textContent);
const CSRF_TOKEN = __CSRF_JSON__;
if (window.history && window.location && window.location.search.indexOf('token=') !== -1) {
  try {
    const _cleanUrl = new URL(window.location.href);
    _cleanUrl.searchParams.delete('token');
    window.history.replaceState(null, '', _cleanUrl.pathname + (_cleanUrl.search || '') + (_cleanUrl.hash || ''));
  } catch (e) {}
}

const PAGE_SIZE = 15;
const state = { repo: '', scene: '', backend: '', outcome: '', q: '', jobsQ: '', jobFilter: 'all', pluginsQ: '', pluginsKind: '' };
const pages = { events: 1, chains: 1, jobs: 1, plugins: 1 };
let curWin = 'all';
let curTab = 'overview';
let timelineMode = 'events';
let activeSnipKey = 'antigravity';
let selectedTraceName = '';
let openMenuId = '';
let snap = null;
let filteredEvents = [];
let filteredChains = [];
let filteredJobs = [];
let drawerState = null;
let lastFocusedEl = null;
let armedResetTarget = '';
let armedResetTimer = null;
let pendingPreset = '';
let toastTimer = null;
let lang = 'en';
let theme = 'dark';
const _sigs = {};

function readLs(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
function lsSet(k, v) { try { localStorage.setItem(k, v); } catch (e) {} }
function t(key, vars) {
  const d = I18N[lang] || I18N.en || {};
  const en = I18N.en || {};
  let s = d[key] != null ? d[key] : (en[key] != null ? en[key] : key);
  if (vars && typeof vars === 'object') {
    Object.keys(vars).forEach(function (vk) {
      const val = vars[vk] != null ? String(vars[vk]) : '';
      s = s.replace(new RegExp('\\{' + vk + '\\}', 'g'), function () { return val; });
    });
  }
  return s;
}
function statusLabel(s) {
  const d = I18N[lang] || I18N.en || {};
  const k = 'status.' + String(s || '');
  return d[k] != null ? d[k] : String(s || '-');
}
function billingLabel(b) {
  const k = 'billing.' + String(b || 'unknown').toLowerCase();
  const d = I18N[lang] || I18N.en || {};
  return d[k] != null ? d[k] : String(b || '-');
}
function guardReasonLabel(r) {
  const k = 'guardReason.' + String(r || '');
  const d = I18N[lang] || I18N.en || {};
  return d[k] != null ? d[k] : String(r || '-');
}
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
    return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c];
  });
}
function renderInlineCodeHtml(str) {
  const parts = String(str || '').split(/`([^`]+)`/g);
  let out = '';
  for (let i = 0; i < parts.length; i++) {
    out += (i % 2 === 1) ? ('<code class="inline-code">' + esc(parts[i]) + '</code>') : esc(parts[i]);
  }
  return out;
}
function clampPct(n) { n = Number(n); if (!isFinite(n)) return 0; return Math.min(100, Math.max(0, n)); }
function fmtTok(n) {
  n = Number(n || 0);
  if (!isFinite(n)) n = 0;
  if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'k';
  return String(n);
}
function fmtMs(ms) { ms = Number(ms || 0); if (!isFinite(ms) || ms <= 0) return '-'; return ms >= 1000 ? (ms / 1000).toFixed(1) + 's' : Math.round(ms) + 'ms'; }
function fmtUsd(v) { return '$' + Number(v || 0).toFixed(4); }
function trunc(s, n) { s = String(s || ''); return s.length > n ? s.slice(0, n) + '…' : s; }
function fmtLocalTs(e) {
  const dt = new Date(e.ts_iso || (e.ts ? e.ts * 1000 : 0));
  if (!isFinite(dt.getTime())) return '-';
  const p2 = function (n) { return String(n).padStart(2, '0'); };
  return p2(dt.getMonth() + 1) + '-' + p2(dt.getDate()) + ' ' + p2(dt.getHours()) + ':' + p2(dt.getMinutes()) + ':' + p2(dt.getSeconds());
}
function _userInteracting() {
  if (openMenuId) return true;
  const tip = document.getElementById('ao-tooltip');
  if (tip && tip.classList.contains('show')) return true;
  const ae = document.activeElement;
  if (ae && ae !== document.body) {
    const tag = String(ae.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'select' || tag === 'textarea') return true;
    if (ae.classList && ae.classList.contains('tip-btn')) return true;
  }
  try {
    const sel = window.getSelection ? String(window.getSelection() || '').trim() : '';
    if (sel.length > 0) return true;
  } catch (e) {}
  return false;
}
function _clearSigs() {
  Object.keys(_sigs).forEach(function (k) { delete _sigs[k]; });
}
function _changed(key, val) {
  let s = '';
  try { s = JSON.stringify(val); } catch (e) { s = String(Date.now()); }
  if (_sigs[key] === s) return false;
  _sigs[key] = s;
  return true;
}

let _tipAnchor = null;
function showTooltip(anchor, tipKey) {
  const tip = document.getElementById('ao-tooltip');
  if (!tip || !anchor || !tipKey) return;
  if (_tipAnchor && _tipAnchor !== anchor) _tipAnchor.removeAttribute('aria-describedby');
  _tipAnchor = anchor;
  anchor.setAttribute('aria-describedby', 'ao-tooltip');
  tip.textContent = t(tipKey);
  tip.classList.add('show');
  tip.setAttribute('aria-hidden', 'false');
  const ar = anchor.getBoundingClientRect();
  const tr = tip.getBoundingClientRect();
  let top = ar.bottom + 8;
  if (top + tr.height > window.innerHeight - 10) top = Math.max(8, ar.top - tr.height - 8);
  let left = ar.left + ar.width / 2 - tr.width / 2;
  left = Math.max(10, Math.min(window.innerWidth - tr.width - 10, left));
  tip.style.top = Math.round(top) + 'px';
  tip.style.left = Math.round(left) + 'px';
}
function hideTooltip() {
  if (_tipAnchor) {
    _tipAnchor.removeAttribute('aria-describedby');
    _tipAnchor = null;
  }
  const tip = document.getElementById('ao-tooltip');
  if (!tip) return;
  tip.classList.remove('show');
  tip.setAttribute('aria-hidden', 'true');
}
function closeAllMenus(restoreFocus) {
  if (!openMenuId) return;
  openMenuId = '';
  document.querySelectorAll('.ao-select.open').forEach(function (el) {
    const trig = el.querySelector('.ao-select-trigger');
    const hadFocus = el.contains(document.activeElement);
    el.classList.remove('open');
    if (trig) {
      trig.setAttribute('aria-expanded', 'false');
      if (restoreFocus && hadFocus && trig.focus) trig.focus();
    }
  });
}

function applyTheme(th) {
  theme = th === 'light' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', theme);
  lsSet('ao_theme', theme);
  const mc = document.getElementById('ao-theme-color');
  if (mc) mc.setAttribute('content', theme === 'light' ? '#f5f4ef' : '#06080d');
  const btn = document.getElementById('theme-toggle');
  if (btn) btn.textContent = theme === 'dark' ? '☾' : '☀';
}
function toggleTheme() { applyTheme(theme === 'dark' ? 'light' : 'dark'); }
function applyI18n() {
  document.documentElement.setAttribute('lang', lang === 'zh' ? 'zh-CN' : 'en');
  document.title = t('app.pageTitle');
  document.querySelectorAll('[data-i18n]').forEach(function (el) { el.textContent = t(el.dataset.i18n); });
  document.querySelectorAll('[data-i18n-placeholder]').forEach(function (el) { el.placeholder = t(el.dataset.i18nPlaceholder); });
  document.querySelectorAll('[data-i18n-title]').forEach(function (el) { el.title = t(el.dataset.i18nTitle); });
  const lb = document.getElementById('lang-toggle');
  if (lb) lb.title = t('header.lang');
  clearArmedReset();
  _clearSigs();
  if (snap) renderAll(true);
  if (drawerState) renderDrawer();
}
function toggleLang() { lang = lang === 'zh' ? 'en' : 'zh'; lsSet('ao_lang', lang); applyI18n(); }

function setMainTab(tab, skipSync) {
  closeAllMenus();
  hideTooltip();
  curTab = (tab === 'models' || tab === 'activity' || tab === 'plugins' || tab === 'system') ? tab : 'overview';
  ['overview', 'models', 'activity', 'plugins', 'system'].forEach(function (name) {
    const panel = document.getElementById('tab-' + name);
    const btn = document.getElementById('tab-btn-' + name);
    const active = curTab === name;
    if (panel) panel.classList.toggle('tab-hidden', !active);
    if (btn) {
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    }
  });
  document.querySelectorAll('#mobileBottomNav button[data-tab]').forEach(function (b) {
    const active = b.dataset.tab === curTab;
    b.classList.toggle('active', active);
    b.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  const wc = document.getElementById('winControls');
  if (wc) wc.classList.toggle('tab-hidden', curTab === 'plugins' || curTab === 'system' || curTab === 'models');
  if (!skipSync) syncUrl();
}

async function api(path, opts) {
  opts = opts || {};
  const headers = Object.assign({ 'X-Offload-Token': CSRF_TOKEN }, opts.headers || {});
  const res = await fetch(path, Object.assign({}, opts, { headers: headers }));
  return res.json();
}
function renderAll(force) {
  renderUpdateBadge();
  renderModelsBadge();
  renderActivityBadge();
  renderDuoPulse(force);
  renderOnboarding(force);
  renderOverviewAlerts(force);
  renderKPIs(force);
  renderFunnel(force);
  renderBreakdown(force);
  renderRecentActivity(force);
  renderModelsTab(force);
  populateFilters(force);
  renderActivityView(force);
  renderBackends(force);
  renderUiService(force);
  renderUpdatePolicy(force);
  renderGuardrails(force);
  renderPlugins(force);
  renderScenesCatalog(force);
}
async function refresh(isPoll) {
  if (isPoll && _userInteracting()) return;
  try {
    const nextSnap = await api('/api/overview?window=' + encodeURIComponent(curWin));
    snap = nextSnap;
    renderAll(!isPoll);
    if (drawerState && drawerState.kind === 'job' && drawerState.data && drawerState.data.job_id) {
      const updated = ((snap && snap.jobs) || []).find(function (j) { return j.job_id === drawerState.data.job_id; });
      if (updated && (updated.status !== drawerState.data.status || updated.updated_at !== drawerState.data.updated_at)) {
        const fresh = await api('/api/jobs/' + encodeURIComponent(updated.job_id));
        if (fresh && drawerState && drawerState.kind === 'job' && drawerState.data.job_id === updated.job_id) {
          drawerState.data = fresh;
          renderDrawer();
        }
      }
    }
    if (!isPoll) syncUrl();
  } catch (err) {
    console.error(err);
    if (!isPoll) showToast(t('toast.refreshFailed'), 'err');
  }
}
function setWin(w) {
  curWin = (w === 'today' || w === '7d' || w === 'all') ? w : 'all';
  document.querySelectorAll('button[data-win]').forEach(function (b) { b.classList.toggle('active', b.dataset.win === curWin); });
  pages.events = 1;
  pages.chains = 1;
  _clearSigs();
  syncUrl();
  refresh(false);
}

function renderUpdateBadge() {
  const el = document.getElementById('updateBadge');
  if (!el) return;
  const upd = (snap && snap.update) || {};
  if ((upd.status === 'update_available' || upd.status === 'restart_required' || upd.status === 'just_upgraded') && upd.receipt_segment) {
    el.textContent = upd.receipt_segment;
    el.title = upd.action_hint || '';
    el.style.display = 'inline-flex';
  } else {
    el.style.display = 'none';
  }
}

function renderActivityBadge() {
  const list = (snap && snap.jobs) || [];
  const activeCount = list.filter(function (j) { return j.status === 'working' || j.status === 'needs_input'; }).length;
  ['activityLiveBadge', 'mobileActivityLiveBadge'].forEach(function (bid) {
    const badge = document.getElementById(bid);
    if (badge) {
      badge.textContent = String(activeCount);
      badge.style.display = activeCount > 0 ? 'inline-flex' : 'none';
    }
  });
  const jcnt = document.getElementById('jobCount');
  if (jcnt) jcnt.textContent = '(' + list.length + ')';
}

function renderDuoPulse(force) {
  const host = document.getElementById('duoPulseRibbon');
  if (!host) return;
  const st = (snap && snap.stats) || {};
  const backends = (snap && snap.backends) || [];
  const ready = backends.filter(function (b) { return (b.status || (b.available ? 'ready' : 'missing')) === 'ready'; });
  const cachePct = clampPct(st.kv_cache_hit_rate_pct);
  const sig = { lang: lang, kv: cachePct.toFixed(1), ready: ready.map(function (b) { return b.name; }), total: backends.length };
  if (!_changed('duo_pulse', sig) && !force) return;
  host.textContent = '';

  const left = _el('div', 'duo-ribbon-left');
  const bars = _el('div', 'pulse-bars' + (cachePct < 60 && (st.runs_total || 0) > 0 ? ' cooling' : ''));
  bars.setAttribute('aria-hidden', 'true');
  for (let i = 0; i < 8; i++) bars.appendChild(_el('i'));
  left.appendChild(bars);

  const warm = cachePct >= 60 || (st.runs_total || 0) === 0;
  const statusEl = _el('span', 'duo-ribbon-status');
  statusEl.appendChild(_el('span', warm ? 'ok' : 'warn', warm ? t('pulse.kvWarm') : t('pulse.kvCooling')));
  statusEl.appendChild(_el('span', 'duo-ribbon-sub', 'KV ' + cachePct.toFixed(1) + '% · ' + ready.length + '/' + backends.length + ' ' + t('pulse.workersReady')));
  left.appendChild(statusEl);
  host.appendChild(left);

  const right = _el('div', 'duo-workers');
  if (ready.length) {
    ready.slice(0, 6).forEach(function (b) {
      const chip = _el('button', 'worker-chip');
      chip.type = 'button';
      chip.dataset.act = 'set-tab';
      chip.dataset.tab = 'system';
      chip.title = (b.name || '') + (b.default_worker_model ? (' · ' + b.default_worker_model) : '');
      chip.appendChild(_el('span', 'worker-dot'));
      chip.appendChild(_el('span', '', b.name || '-'));
      right.appendChild(chip);
    });
  } else {
    right.appendChild(_el('span', 'duo-ribbon-sub', t('pulse.noWorkers')));
  }
  host.appendChild(right);
}

function renderOverviewAlerts(force) {
  const host = document.getElementById('overviewAlertSlot');
  if (!host) return;
  const list = (snap && snap.jobs) || [];
  const activeJobs = list.filter(function (j) { return j.status === 'working' || j.status === 'needs_input'; });
  const degraded = ((snap && snap.scores) || []).filter(function (s) { return s.band === 'degraded' || s.flagship_leak_blocked; });
  const fbWarns = Array.isArray(snap && snap.fallback_warnings) ? snap.fallback_warnings : [];
  const bud = (snap && snap.budget) || {};
  const dailyCap = (bud.limits || {}).daily_usd;
  const dailyPct = dailyCap ? clampPct((Number((bud.daily || {}).usd || 0) / Number(dailyCap)) * 100) : 0;
  const hasBudWarn = !!dailyCap && dailyPct >= 80;
  const sig = {
    lang: lang,
    jobs: activeJobs.map(function (j) { return [j.job_id, j.status, j.updated_at, j.resumed_by, !!j.input_request]; }),
    deg: degraded.map(function (s) { return [s.target_key, s.bucket, s.score, !!s.flagship_leak_blocked]; }),
    fb: fbWarns.slice(0, 4),
    bw: hasBudWarn ? Math.round(dailyPct) : 0
  };
  if (!_changed('ov_alerts', sig) && !force) return;
  host.textContent = '';
  if (!activeJobs.length && !degraded.length && !fbWarns.length && !hasBudWarn) {
    host.classList.add('tab-hidden');
    return;
  }
  host.classList.remove('tab-hidden');

  if (degraded.length || fbWarns.length || hasBudWarn) {
    const actWrap = _el('div', 'alert-strip');
    const actHead = _el('div', 'alert-head');
    actHead.appendChild(_el('strong', '', t('action.title') + ' (' + (degraded.length + Math.min(fbWarns.length, 3) + (hasBudWarn ? 1 : 0)) + ')'));
    actWrap.appendChild(actHead);
    const items = _el('div', 'action-list');
    degraded.slice(0, 3).forEach(function (s) {
      const row = _el('div', 'action-item ' + (s.flagship_leak_blocked ? 'err' : 'warn'));
      const txt = s.flagship_leak_blocked
        ? (t('models.leakBlocked') + ': ' + (s.target_key || '-'))
        : t('action.degraded', { target: s.target_key || '-', scene: s.bucket || '-', score: Number(s.score || 0).toFixed(1) });
      row.appendChild(_el('span', 'mono', txt));
      const cta = _el('button', 'btn-sm', t('action.switchModel'));
      cta.type = 'button';
      cta.dataset.act = 'set-tab';
      cta.dataset.tab = 'models';
      row.appendChild(cta);
      items.appendChild(row);
    });
    fbWarns.slice(0, 2).forEach(function (w) {
      const wMsg = typeof w === 'string' ? w : (w.message || w.code || JSON.stringify(w));
      const row = _el('div', 'action-item warn');
      row.appendChild(_el('span', '', t('action.fallbackWarn', { msg: trunc(wMsg, 120) })));
      const cta = _el('button', 'btn-sm', t('action.managePools'));
      cta.type = 'button';
      cta.dataset.act = 'set-tab';
      cta.dataset.tab = 'models';
      row.appendChild(cta);
      items.appendChild(row);
    });
    if (hasBudWarn) {
      const row = _el('div', 'action-item ' + (dailyPct >= 100 ? 'err' : 'warn'));
      row.appendChild(_el('span', '', t('action.budgetWarn', { pct: Math.round(dailyPct) })));
      const cta = _el('button', 'btn-sm', t('nav.system'));
      cta.type = 'button';
      cta.dataset.act = 'set-tab';
      cta.dataset.tab = 'system';
      row.appendChild(cta);
      items.appendChild(row);
    }
    actWrap.appendChild(items);
    host.appendChild(actWrap);
  }

  if (activeJobs.length) {
    const wrap = _el('div', 'alert-strip');
    const head = _el('div', 'alert-head');
    head.appendChild(_el('strong', '', t('overview.runningTitle') + ' (' + activeJobs.length + ')'));
    const jump = _el('button', 'link-btn', t('overview.openActivity'));
    jump.type = 'button';
    jump.dataset.act = 'goto-jobs';
    head.appendChild(jump);
    wrap.appendChild(head);

    const chipJobs = activeJobs.filter(function (j) { return j.status === 'working' || (j.status === 'needs_input' && !j.input_request); });
    if (chipJobs.length) {
      const row = _el('div', 'pill-group');
      chipJobs.slice(0, 8).forEach(function (j) {
        const btn = _el('button', 'btn-sm', j.job_id + ' · ' + (j.scene || '-') + ' (' + statusLabel(j.status) + ')');
        btn.type = 'button';
        btn.dataset.act = 'open-job';
        btn.dataset.jobId = j.job_id;
        row.appendChild(btn);
      });
      wrap.appendChild(row);
    }
    activeJobs.filter(function (j) { return j.status === 'needs_input' && j.input_request; }).forEach(function (j) {
      wrap.appendChild(_buildNeedsInputPauseCard(j));
    });
    host.appendChild(wrap);
  }
}

function tipIconHtml(tipKey) {
  return '<button type="button" class="tip-btn" data-tip-key="' + esc(tipKey) + '" aria-label="Help">?</button>';
}

function renderKPIs(force) {
  const st = (snap && snap.stats) || {};
  const bud = (snap && snap.budget) || {};
  const billingCfg = (snap && snap.billing) || {};
  if (!_changed('kpi', { lang: lang, win: curWin, st: st, bud: bud, b: billingCfg.brain }) && !force) return;

  const daily = bud.daily || {};
  const limits = bud.limits || {};
  const gMap = st.guardrail_catches || {};
  const gEntries = Object.entries(gMap).sort(function (a, b) { return Number(b[1] || 0) - Number(a[1] || 0); });
  const gCount = gEntries.reduce(function (a, kv) { return a + Number(kv[1] || 0); }, 0);
  const dailyCap = limits.daily_usd;
  const pct = dailyCap ? clampPct((Number(daily.usd || 0) / Number(dailyCap)) * 100) : 0;
  const barCls = pct >= 100 ? 'err' : (pct >= 80 ? 'warn' : 'accent');
  const gTop2 = gEntries.slice(0, 2).map(function (kv) { return '<span class="pill" title="' + esc(kv[0]) + '">' + esc(guardReasonLabel(kv[0])) + ': ' + esc(kv[1]) + '</span>'; }).join('');
  const gSubHtml = gCount > 0
    ? ('<div class="pill-group">' + gTop2 + '</div><button type="button" class="link-btn" data-act="view-guardrails">' + esc(t('kpi.viewGuardrails')) + '</button>')
    : esc(t('kpi.clean'));
  const capTxt = dailyCap ? ('$' + dailyCap) : t('kpi.unlimited');
  const wastedUsd = Number(st.total_wasted_usd || 0);
  const wastedSub = wastedUsd > 0 ? ('<span class="warn">' + esc(t('kpi.wasted')) + ': ' + fmtUsd(wastedUsd) + '</span>') : '';
  const unmDaily = Number(daily.unmetered_runs || 0);
  const unmSub = unmDaily > 0 ? ('<span class="pill st-unmetered">' + unmDaily + ' ' + esc(t('kpi.unmetered')) + '</span>') : '';
  const nativeRuns = Number(st.native_runs || 0);
  const nativeSub = nativeRuns > 0 ? ('<span class="pill st-working">' + nativeRuns + ' ' + esc(t('kpi.native')) + '</span>') : '';
  const lowRoiRuns = Number(st.low_roi_runs || 0);
  const lowRoiSub = lowRoiRuns > 0 ? ('<span class="pill st-partial_timeout">' + lowRoiRuns + ' ' + esc(t('kpi.lowRoi')) + '</span>') : '';
  const brainBill = st.brain_billing || billingCfg.brain || 'api';
  const isQuotaFirst = brainBill === 'subscription' || brainBill === 'free';
  const wbCounts = st.worker_billing_counts || {};
  const hasApiWorkers = Number(wbCounts.api || 0) > 0;
  const offloadedCalls = Number(st.flagship_calls_offloaded != null ? st.flagship_calls_offloaded : (st.runs_ok || 0));
  const cachePct = clampPct(st.kv_cache_hit_rate_pct);
  const cacheValCls = cachePct >= 80 ? 'ok' : '';
  const card2Html = isQuotaFirst
    ? ('<div class="kpi kpi-hero"><div class="lbl">' + esc(t('kpi.quotaProtected')) + tipIconHtml('tip.kpiSaved') + '</div><div class="val ok">' + offloadedCalls + '</div><div class="sub"><span>' + esc(t('kpi.billing')) + ': ' + esc(billingLabel(brainBill)) + '</span>' + (hasApiWorkers && Number(st.total_est_saved_usd || 0) > 0 ? ('<span>· ' + esc(t('kpi.refSaved')) + ' ' + fmtUsd(st.total_est_saved_usd) + '</span>') : '') + wastedSub + '</div></div>')
    : ('<div class="kpi kpi-hero"><div class="lbl">' + esc(t('kpi.saved')) + tipIconHtml('tip.kpiSaved') + '</div><div class="val ok">' + fmtUsd(st.total_est_saved_usd) + '</div><div class="sub"><span>' + esc(t('kpi.workerSpent')) + ': ' + fmtUsd(st.total_worker_cost_usd) + '</span>' + wastedSub + '</div></div>');
  const direct = st.hook_observed_direct_ratio;
  let directVal = 'n/a';
  let directCls = 'muted';
  let directSub = esc(t('kpi.directRatioNa'));
  if (direct && typeof direct === 'object' && direct.ratio_pct != null) {
    const dp = clampPct(direct.ratio_pct);
    directVal = dp.toFixed(1) + '%';
    directCls = dp <= 35 ? 'ok' : (dp <= 60 ? '' : 'warn');
    directSub = '<span>' + esc(t('kpi.directRatioOffloaded')) + ': ' + (100 - dp).toFixed(1) + '% (' + (direct.offload_runs || 0) + '/' + (direct.denominator || 0) + ')</span>';
  }
  document.getElementById('kpiStrip').innerHTML =
    '<div class="kpi kpi-hero"><div class="lbl">' + esc(t('kpi.shielded')) + tipIconHtml('tip.kpiShielded') + '</div><div class="val ok">' + fmtTok(st.total_shielded_tokens) + '</div><div class="sub"><span>' + (st.runs_total || 0) + ' ' + esc(t('kpi.runs')) + '</span>' + nativeSub + lowRoiSub + '</div></div>' +
    card2Html +
    '<div class="kpi"><div class="lbl">' + esc(t('kpi.cache')) + tipIconHtml('tip.kpiCache') + '</div><div class="val ' + cacheValCls + '">' + cachePct.toFixed(1) + '%</div><div class="sub"><span>' + esc(t('kpi.fallbacks')) + ': ' + (st.fallback_runs || 0) + '</span></div></div>' +
    '<div class="kpi"><div class="lbl">' + esc(t('kpi.directRatio')) + tipIconHtml('tip.kpiDirectRatio') + '</div><div class="val ' + directCls + '">' + directVal + '</div><div class="sub">' + directSub + '</div></div>' +
    '<div class="kpi"><div class="lbl">' + esc(t('kpi.guardrails')) + tipIconHtml('tip.kpiGuardrails') + '</div><div class="val warn">' + gCount + '</div><div class="sub">' + gSubHtml + '</div></div>' +
    '<div class="kpi"><div class="lbl">' + esc(t('kpi.spend')) + tipIconHtml('tip.kpiSpend') + '</div><div class="val">' + fmtUsd(daily.usd) + '</div><div class="sub"><span>' + fmtTok(daily.tokens) + ' ' + esc(t('kpi.tokens')) + ' · ' + esc(t('kpi.cap')) + ': ' + esc(capTxt) + '</span>' + unmSub + '</div>' + (dailyCap ? '<div class="bar-wrap"><div class="bar-fill ' + barCls + '" style="width:' + pct + '%"></div></div>' : '') + '</div>';
}

function _isSafeExternalHttpsUrl(raw) {
  if (!raw || typeof raw !== 'string') return false;
  if (/[\r\n\t\s]/.test(raw.trim())) return false;
  try {
    const u = new URL(raw.trim());
    if (u.protocol !== 'https:' || u.username || u.password) return false;
    const host = (u.hostname || '').toLowerCase().replace(/^\[|\]$/g, '').replace(/\.$/, '');
    if (!host) return false;
    if (host === 'localhost' || host.endsWith('.localhost') || host.endsWith('.local') || host.endsWith('.internal')) return false;
    if (host === '::1' || host === '0.0.0.0' || host.startsWith('127.') || host.startsWith('10.') || host.startsWith('192.168.') || host.startsWith('169.254.')) return false;
    if (/^172\.(1[6-9]|2\d|3[01])\./.test(host) || /^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\./.test(host)) return false;
    if (/^(fc|fd|fe80|::ffff:)/i.test(host)) return false;
    if (!host.includes('.') && !host.includes(':')) return false;
    return true;
  } catch (e) {
    return false;
  }
}

function _formatPauseExpiry(expiresAt) {
  if (!expiresAt || typeof expiresAt !== 'string') return { expired: false, label: '' };
  const ts = Date.parse(expiresAt);
  if (!isFinite(ts)) return { expired: false, label: '' };
  const diffSec = Math.floor((ts - Date.now()) / 1000);
  if (diffSec <= 0) return { expired: true, label: t('jobs.pause.expired') };
  const hrs = Math.floor(diffSec / 3600);
  const mins = Math.floor((diffSec % 3600) / 60);
  const secs = diffSec % 60;
  const dur = hrs > 0 ? (hrs + 'h ' + mins + 'm') : (mins + 'm ' + secs + 's');
  return { expired: false, label: t('jobs.pause.expiresIn') + ' ' + dur };
}

function _shellQuoteArg(s) {
  const clean = String(s || '').replace(/[\r\n]+/g, ' ');
  return "'" + clean.replace(/'/g, "'\\''") + "'";
}

function _buildNeedsInputPauseCard(job) {
  const ir = (job && job.input_request) || {};
  const kind = String(ir.kind || 'clarification');
  const jobId = String((job && job.job_id) || '');
  const exp = _formatPauseExpiry(ir.expires_at);
  const resumedBy = job && job.resumed_by ? String(job.resumed_by) : '';

  const card = _el('div', 'pause-card' + (exp.expired ? ' expired' : ''));
  card.dataset.jobId = jobId;

  const head = _el('div', 'pause-head');
  const left = _el('div', 'pill-group');
  const kindMap = {
    clarification: t('jobs.pause.clarification'),
    auth_login: t('jobs.pause.authLogin'),
    captcha: t('jobs.pause.captcha'),
    approval: t('jobs.pause.approval'),
  };
  left.appendChild(_el('span', 'pause-kind', kindMap[kind] || kind));
  left.appendChild(_el('span', 'mono', jobId));
  if (resumedBy) {
    left.appendChild(_el('span', 'pill', t('jobs.pause.resumedBy') + ': ' + resumedBy));
  }
  head.appendChild(left);
  if (exp.label) {
    head.appendChild(_el('span', 'pause-expiry' + (exp.expired ? ' expired' : ''), exp.label));
  }
  card.appendChild(head);

  if (ir.prompt) {
    card.appendChild(_el('div', 'pause-prompt', String(ir.prompt)));
  }

  if (kind === 'clarification') {
    const choices = Array.isArray(ir.choices) ? ir.choices : [];
    const defaultChoice = choices.length ? String(choices[0]) : '<your reply>';
    const defaultCmd = 'python3 scripts/offload.py resume ' + jobId + ' --input ' + _shellQuoteArg(defaultChoice);
    if (choices.length && !exp.expired && !resumedBy) {
      card.appendChild(_el('div', 'pause-note', t('jobs.pause.choicesHint')));
      const row = _el('div', 'pause-choices');
      choices.forEach(function (ch, idx) {
        const btn = _el('button', 'choice-chip' + (idx === 0 ? ' active' : ''), String(ch));
        btn.type = 'button';
        btn.dataset.act = 'pick-pause-choice';
        btn.dataset.jobId = jobId;
        btn.dataset.choice = String(ch);
        row.appendChild(btn);
      });
      card.appendChild(row);
    }
    if (!exp.expired && !resumedBy) {
      const cmdRow = _el('div', 'pause-cmd-row');
      cmdRow.appendChild(_el('code', 'pause-cmd', defaultCmd));
      const copyBtn = _el('button', 'btn-sm', t('jobs.pause.copyCmd'));
      copyBtn.type = 'button';
      copyBtn.dataset.act = 'copy-text';
      copyBtn.dataset.copyText = defaultCmd;
      copyBtn.dataset.origLabel = t('jobs.pause.copyCmd');
      cmdRow.appendChild(copyBtn);
      card.appendChild(cmdRow);
      card.appendChild(_el('div', 'pause-note', t('jobs.pause.brainHint')));
    }
  } else {
    if (ir.action_url && _isSafeExternalHttpsUrl(ir.action_url)) {
      card.appendChild(_el('div', 'pause-warn', t('jobs.pause.externalUrlWarn')));
      const urlRow = _el('div', 'pause-cmd-row');
      urlRow.appendChild(_el('code', 'pause-cmd', String(ir.action_url)));
      const copyUrlBtn = _el('button', 'btn-sm', t('jobs.pause.copyUrl'));
      copyUrlBtn.type = 'button';
      copyUrlBtn.dataset.act = 'copy-text';
      copyUrlBtn.dataset.copyText = String(ir.action_url);
      copyUrlBtn.dataset.origLabel = t('jobs.pause.copyUrl');
      urlRow.appendChild(copyUrlBtn);
      card.appendChild(urlRow);
    } else if (ir.action_url_blocked) {
      card.appendChild(_el('div', 'pause-warn', t('jobs.pause.blockedUrlWarn')));
    }
    if (!exp.expired && !resumedBy) {
      const ttyCmd = 'python3 scripts/offload.py resume ' + jobId + ' --confirmed';
      const cmdRow = _el('div', 'pause-cmd-row');
      cmdRow.appendChild(_el('code', 'pause-cmd', ttyCmd));
      const copyBtn = _el('button', 'btn-sm', t('jobs.pause.copyCmd'));
      copyBtn.type = 'button';
      copyBtn.dataset.act = 'copy-text';
      copyBtn.dataset.copyText = ttyCmd;
      copyBtn.dataset.origLabel = t('jobs.pause.copyCmd');
      cmdRow.appendChild(copyBtn);
      card.appendChild(cmdRow);
      card.appendChild(_el('div', 'pause-note', t('jobs.pause.ttyHint')));
    }
  }
  return card;
}

function progressBarHtml(pct, toneCls) {
  const w = clampPct(pct);
  const visW = w > 0 ? Math.max(2, w) : 0;
  return '<div class="bar-track" aria-hidden="true"><div class="bar-fill ' + esc(toneCls || 'accent') + '" style="width:' + visW.toFixed(1) + '%"></div></div>';
}

function renderFunnel(force) {
  const body = document.getElementById('funnelBody');
  const cnt = document.getElementById('funnelCount');
  if (!body) return;
  const attr = (snap && snap.attribution) || {};
  const list = attr.scene_funnel || [];
  if (!_changed('funnel', { lang: lang, list: list, brain: (snap && snap.billing && snap.billing.brain) || '' }) && !force) return;
  if (cnt) cnt.textContent = list.length + ' ' + t('funnel.scenesUnit') + ' · ' + t('pulse.sceneHint');
  if (!list.length) {
    body.innerHTML = '<div class="empty">' + esc(t('funnel.empty')) + '</div>';
    return;
  }
  const billingCfg = (snap && snap.billing) || {};
  const brainBill = ((snap && snap.stats) || {}).brain_billing || billingCfg.brain || 'api';
  const isQuotaFirst = brainBill === 'subscription' || brainBill === 'free';
  const rows = list.map(function (item) {
    const badges = (item.stall_runs ? '<span class="pill st-stall_detected">' + esc(t('funnel.stall')) + ': ' + item.stall_runs + '</span>' : '') +
      (item.low_roi_runs ? '<span class="pill st-partial_timeout">' + esc(t('kpi.lowRoi')) + ': ' + item.low_roi_runs + '</span>' : '');
    const wasteMeta = isQuotaFirst
      ? (item.failed + '/' + item.runs + ' (' + clampPct(item.waste_share_pct).toFixed(1) + '%)')
      : (fmtUsd(item.wasted_usd) + ' · ' + item.failed + '/' + item.runs + ' (' + clampPct(item.waste_share_pct).toFixed(1) + '%)');
    return '<tr class="row-click" tabindex="0" data-act="filter-scene" data-scene="' + esc(item.scene) + '">' +
      '<td><div class="pill-group"><span class="pill">' + esc(item.scene) + '</span>' + badges + '</div><div class="funnel-meta">' + item.runs + ' ' + esc(t('kpi.runs')) + ' · ' + item.ok + ' ' + esc(t('funnel.ok')) + '</div></td>' +
      '<td>' + progressBarHtml(item.duration_share_pct, 'ice') + '<div class="funnel-meta">' + fmtMs(item.duration_ms) + ' (' + clampPct(item.duration_share_pct).toFixed(1) + '%) · ' + esc(t('funnel.median')) + ' ' + fmtMs(item.median_duration_ms) + '</div></td>' +
      '<td>' + progressBarHtml(item.shielded_share_pct || item.token_share_pct, 'ok') + '<div class="funnel-meta">' + fmtTok(item.total_tokens) + ' ' + esc(t('kpi.tokens')) + ' (' + clampPct(item.token_share_pct).toFixed(1) + '%) · ' + esc(t('funnel.shielded')) + ' ' + fmtTok(item.shielded_tokens) + ' (' + clampPct(item.shielded_share_pct).toFixed(1) + '%)</div></td>' +
      '<td>' + progressBarHtml(item.waste_share_pct, 'err') + '<div class="funnel-meta">' + esc(wasteMeta) + '</div></td>' +
      '</tr>';
  }).join('');
  body.innerHTML = '<table><thead><tr>' +
    '<th>' + esc(t('funnel.scene')) + '</th>' +
    '<th><span class="with-tip">' + esc(t('funnel.duration')) + tipIconHtml('tip.funnelDuration') + '</span></th>' +
    '<th><span class="with-tip">' + esc(t('funnel.tokens')) + tipIconHtml('tip.funnelTokens') + '</span></th>' +
    '<th><span class="with-tip">' + esc(t('funnel.waste')) + tipIconHtml('tip.funnelWaste') + '</span></th>' +
    '</tr></thead><tbody>' + rows + '</tbody></table>';
}

function renderRecentActivity(force) {
  const body = document.getElementById('recentBody');
  const btn = document.getElementById('recentViewAllBtn');
  if (!body) return;
  const evs = (snap && snap.events) || [];
  const totalCount = Number((snap && snap.total_events != null) ? snap.total_events : evs.length);
  if (btn) btn.textContent = t('overview.viewAll') + ' (' + totalCount + ') →';
  const top5 = evs.slice(0, 5);
  if (!_changed('recent5', { lang: lang, total: totalCount, rows: top5.map(function (e) { return [e.ts, e.scene, e.outcome, e.duration_ms]; }) }) && !force) return;
  if (!top5.length) {
    body.innerHTML = '<div class="empty">' + esc(t('overview.recentEmpty')) + '</div>';
    return;
  }
  const fbMap = (snap && snap.feedback_applied) || {};
  const rows = top5.map(function (e, i) {
    const votes = (e.run_id && fbMap[e.run_id]) || [];
    const voteBadge = votes.map(function (v) { return '<span class="pill ' + (v === 'up' ? 'band-trusted' : 'band-degraded') + '">' + (v === 'up' ? '👍' : '👎') + '</span>'; }).join('');
    return '<tr class="row-click" tabindex="0" data-act="open-recent" data-ridx="' + i + '">' +
      '<td class="mono num muted nowrap" data-label="' + esc(t('audit.time')) + '">' + esc(fmtLocalTs(e)) + '</td>' +
      '<td class="trunc-cell" data-label="' + esc(t('audit.repo')) + '" title="' + esc(e.cwd_name || '-') + '">' + esc(e.cwd_name || '-') + '</td>' +
      '<td data-label="' + esc(t('audit.scene')) + '"><span class="pill">' + esc(e.scene || '-') + '</span></td>' +
      '<td class="mono trunc-cell" data-label="' + esc(t('audit.backendModel')) + '" title="' + esc((e.backend || '-') + ' / ' + (e.model || '-')) + '">' + esc((e.backend || '-') + ' / ' + (e.model || '-')) + '</td>' +
      '<td data-label="' + esc(t('audit.outcome')) + '"><div class="pill-group nowrap"><span class="pill st-' + esc(e.outcome) + '">' + esc(statusLabel(e.outcome)) + '</span>' + voteBadge + '</div></td>' +
      '<td class="mono num nowrap" data-label="' + esc(t('drawer.duration')) + '">' + fmtMs(e.duration_ms) + '</td>' +
      '<td class="mono num nowrap" data-label="' + esc(t('drawer.shielded')) + '">' + fmtTok(e.shielded_tokens) + '</td>' +
      '</tr>';
  }).join('');
  body.innerHTML = '<table class="mobile-cards"><thead><tr><th>' + esc(t('audit.time')) + '</th><th>' + esc(t('audit.repo')) + '</th><th>' + esc(t('audit.scene')) + '</th><th>' + esc(t('audit.backendModel')) + '</th><th>' + esc(t('audit.outcome')) + '</th><th>' + esc(t('drawer.duration')) + '</th><th>' + esc(t('drawer.shielded')) + '</th></tr></thead><tbody>' + rows + '</tbody></table>';
}

function populateFilters(force) {
  const evs = (snap && snap.events) || [];
  const traces = (snap && snap.traces) || [];
  const keyObj = {
    lang: lang,
    repos: Array.from(new Set(evs.map(function (e) { return e.cwd_name; }).filter(Boolean))).sort(),
    scenes: Array.from(new Set(evs.map(function (e) { return e.scene; }).filter(Boolean))).sort(),
    backends: Array.from(new Set(evs.map(function (e) { return e.backend; }).filter(Boolean))).sort(),
    outcomes: Array.from(new Set(evs.map(function (e) { return e.outcome; }).filter(Boolean))).sort(),
    traces: traces.map(function (tr) { return tr.name; }),
    st: [state.repo, state.scene, state.backend, state.outcome, selectedTraceName]
  };
  if (!_changed('filters', keyObj) && !force) return;

  const spec = [
    ['fRepo', 'filters.allRepos', 'repo', keyObj.repos],
    ['fScene', 'filters.allScenes', 'scene', keyObj.scenes],
    ['fBackend', 'filters.allBackends', 'backend', keyObj.backends],
    ['fOutcome', 'filters.allOutcomes', 'outcome', keyObj.outcomes]
  ];
  spec.forEach(function (row) {
    const el = document.getElementById(row[0]);
    if (!el) return;
    let extra = '';
    if (row[0] === 'fOutcome') {
      extra = '<option value="__guardrail__">' + esc(t('filters.guardrailOnly')) + '</option>';
    }
    el.innerHTML = '<option value="">' + esc(t(row[1])) + '</option>' + extra + row[3].map(function (v) {
      return '<option value="' + esc(v) + '">' + esc(row[0] === 'fOutcome' ? statusLabel(v) : v) + '</option>';
    }).join('');
    el.value = state[row[2]] || '';
  });
  const tp = document.getElementById('trace-picker');
  if (tp) {
    tp.innerHTML = '<option value="">' + esc(t('audit.pickTrace')) + '</option>' + traces.map(function (tr) {
      return '<option value="' + esc(tr.name) + '">' + esc(tr.name) + '</option>';
    }).join('');
    tp.value = selectedTraceName || '';
  }

  // Render custom zero-dep Popover Select Menus cleanly (with crisp right-side chevron zone)
  const host = document.getElementById('customFilterMenus');
  if (!host) return;
  host.textContent = '';
  spec.forEach(function (row) {
    const opts = [{ value: '', label: t(row[1]) }];
    if (row[0] === 'fOutcome') {
      opts.push({ value: '__guardrail__', label: t('filters.guardrailOnly') });
    }
    row[3].forEach(function (v) {
      opts.push({ value: v, label: row[0] === 'fOutcome' ? statusLabel(v) : v });
    });
    const curVal = state[row[2]] || '';
    host.appendChild(_buildCustomSelect(row[0], t(row[1]), opts, curVal, 'select-filter', false));
  });
  const traceOpts = traces.map(function (tr) { return { value: tr.name, label: tr.name }; });
  const traceLabel = t('audit.pickTrace') + (traces.length ? (' (' + traces.length + ')') : '');
  host.appendChild(_buildCustomSelect('trace-picker', traceLabel, traceOpts, '', 'select-trace', true));
}

function setTimelineMode(mode, skipSync) {
  closeAllMenus();
  timelineMode = (mode === 'chains' || mode === 'jobs') ? mode : 'events';
  ['events', 'chains', 'jobs'].forEach(function (m) {
    const b = document.getElementById('view-' + m);
    if (b) b.classList.toggle('active', timelineMode === m);
  });
  const ef = document.getElementById('eventsFilterBar');
  const jf = document.getElementById('jobsFilterBar');
  const jp = document.getElementById('jobsPauseList');
  const eb = document.getElementById('eventsBody');
  const jb = document.getElementById('jobsBody');
  const isJobs = timelineMode === 'jobs';
  if (ef) ef.classList.toggle('tab-hidden', isJobs);
  if (jf) jf.classList.toggle('tab-hidden', !isJobs);
  if (jp) jp.classList.toggle('tab-hidden', !isJobs);
  if (eb) eb.classList.toggle('tab-hidden', isJobs);
  if (jb) jb.classList.toggle('tab-hidden', !isJobs);
  if (!skipSync) syncUrl();
  renderActivityView(true);
}

function renderActivityView(force) {
  if (timelineMode === 'jobs') { renderJobs(force); return; }
  if (timelineMode === 'chains') { renderChains(force); return; }
  renderEvents(force);
}

function _renderPager(hostId, target, total, page, totalInWindow) {
  const host = document.getElementById(hostId);
  if (!host) return;
  host.textContent = '';
  if (total <= PAGE_SIZE && (!totalInWindow || totalInWindow <= total)) {
    host.classList.add('tab-hidden');
    return;
  }
  host.classList.remove('tab-hidden');
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const start = total === 0 ? 0 : ((page - 1) * PAGE_SIZE + 1);
  const end = Math.min(total, page * PAGE_SIZE);
  let info = t('pager.showing') + ' ' + start + '–' + end + ' / ' + t('pager.of') + ' ' + total;
  if (totalInWindow && totalInWindow > total) {
    info += ' (' + totalInWindow + ' ' + t('pager.total') + ')';
  }
  host.appendChild(_el('span', 'mono num', info));
  const ctrls = _el('div', 'pager-controls');
  const prev = _el('button', 'btn-sm', t('pager.prev'));
  prev.type = 'button';
  prev.disabled = page <= 1;
  prev.dataset.act = 'page-step';
  prev.dataset.target = target;
  prev.dataset.page = String(Math.max(1, page - 1));
  const next = _el('button', 'btn-sm', t('pager.next'));
  next.type = 'button';
  next.disabled = page >= totalPages;
  next.dataset.act = 'page-step';
  next.dataset.target = target;
  next.dataset.page = String(Math.min(totalPages, page + 1));
  ctrls.appendChild(prev);
  ctrls.appendChild(_el('span', 'mono num', t('pager.page') + ' ' + page + ' / ' + totalPages));
  ctrls.appendChild(next);
  host.appendChild(ctrls);
}

function renderJobs(force) {
  const raw = (snap && snap.jobs) || [];
  const pauseHost = document.getElementById('jobsPauseList');
  const activePauses = raw.filter(function (j) { return j.status === 'needs_input' && j.input_request; });
  if (pauseHost && (_changed('jobs_pause', { lang: lang, p: activePauses.map(function (j) { return [j.job_id, j.updated_at, j.resumed_by]; }) }) || force)) {
    pauseHost.textContent = '';
    activePauses.forEach(function (j) { pauseHost.appendChild(_buildNeedsInputPauseCard(j)); });
  }

  const q = (state.jobsQ || '').toLowerCase();
  const f = state.jobFilter || 'all';
  const list = raw.filter(function (j) {
    const st = String(j.status || '');
    if (f === 'active' && st !== 'working' && st !== 'needs_input') return false;
    if (f === 'completed' && st !== 'completed') return false;
    if (f === 'failed' && (st === 'working' || st === 'needs_input' || st === 'completed')) return false;
    if (q) {
      const hay = [j.job_id, j.status, j.scene, j.error, j.cwd].join(' ').toLowerCase();
      if (hay.indexOf(q) < 0) return false;
    }
    return true;
  }).sort(function (a, b) {
    const prio = function (j) { return (j.status === 'needs_input') ? 0 : (j.status === 'working' ? 1 : 2); };
    const pa = prio(a), pb = prio(b);
    if (pa !== pb) return pa - pb;
    return String(b.updated_at || b.created_at || '').localeCompare(String(a.updated_at || a.created_at || ''));
  });
  filteredJobs = list;
  const totalPages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
  if (pages.jobs > totalPages) pages.jobs = totalPages;
  if (pages.jobs < 1) pages.jobs = 1;

  if (!_changed('jobs_tbl', { lang: lang, f: f, q: q, p: pages.jobs, ids: list.map(function (j) { return [j.job_id, j.status, j.updated_at]; }) }) && !force) return;
  const body = document.getElementById('jobsBody');
  if (!list.length) {
    body.innerHTML = '<div class="empty">' + renderInlineCodeHtml(t('jobs.empty')) + '</div>';
    _renderPager('activityPager', 'jobs', 0, 1, 0);
    return;
  }
  const offset = (pages.jobs - 1) * PAGE_SIZE;
  const slice = list.slice(offset, offset + PAGE_SIZE);
  const rows = slice.map(function (j) {
    const note = j.error || (j.partial ? t('jobs.partial') : '');
    const cancelBtn = j.status === 'working'
      ? '<button class="btn-sm danger" type="button" data-act="cancel-job" data-job-id="' + esc(j.job_id) + '">' + esc(t('jobs.cancel')) + '</button>'
      : '';
    return '<tr class="row-click" tabindex="0" data-act="open-job" data-job-id="' + esc(j.job_id) + '">' +
      '<td class="mono nowrap">' + esc(j.job_id) + '</td>' +
      '<td><span class="pill st-' + esc(j.status) + '">' + esc(statusLabel(j.status)) + '</span></td>' +
      '<td><span class="pill">' + esc(j.scene || '-') + '</span></td>' +
      '<td class="mono num nowrap">' + esc(j.pid || '-') + '</td>' +
      '<td class="muted msg-cell" title="' + esc(note) + '">' + esc(note || '-') + '</td>' +
      '<td><div class="controls"><button class="btn-sm" type="button" data-act="open-job" data-job-id="' + esc(j.job_id) + '">' + esc(t('jobs.brief')) + '</button>' + cancelBtn + '</div></td>' +
      '</tr>';
  }).join('');
  body.innerHTML = '<table><thead><tr><th>' + esc(t('jobs.jobId')) + '</th><th>' + esc(t('jobs.status')) + '</th><th>' + esc(t('jobs.scene')) + '</th><th>' + esc(t('jobs.pid')) + '</th><th>' + esc(t('jobs.note')) + '</th><th>' + esc(t('jobs.actions')) + '</th></tr></thead><tbody>' + rows + '</tbody></table>';
  _renderPager('activityPager', 'jobs', list.length, pages.jobs, 0);
}

async function cancelJob(id, btn) {
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/jobs/' + encodeURIComponent(id) + '/cancel', { method: 'POST' });
    if (!res || res.error) { showToast(t('toast.actionFailed'), 'err'); }
    else { showToast(t('toast.jobCancelled'), 'ok'); }
    await refresh(false);
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function renderChains(force) {
  const body = document.getElementById('eventsBody');
  const q = (state.q || '').toLowerCase();
  const chains = (((snap && snap.attribution) || {}).task_chains || []).filter(function (c) {
    if (state.repo && c.cwd_name !== state.repo) return false;
    if (state.scene && (c.stages || []).indexOf(state.scene) < 0) return false;
    if (q) {
      const hay = [c.chain_id, c.cwd_name].concat(c.stages || []).join(' ').toLowerCase();
      if (hay.indexOf(q) < 0) return false;
    }
    return true;
  });
  filteredChains = chains;
  const totalPages = Math.max(1, Math.ceil(chains.length / PAGE_SIZE));
  if (pages.chains > totalPages) pages.chains = totalPages;
  if (pages.chains < 1) pages.chains = 1;
  const offset = (pages.chains - 1) * PAGE_SIZE;
  const pageChains = chains.slice(offset, offset + PAGE_SIZE);
  const cSig = pageChains.map(function (c) { return [c.chain_id, c.steps_count, c.total_duration_ms, c.total_cost_usd]; });
  if (!_changed('chains_tbl', { lang: lang, p: pages.chains, q: q, repo: state.repo, sc: state.scene, n: chains.length, rows: cSig }) && !force) return;
  if (!chains.length) {
    body.innerHTML = '<div class="empty">' + esc(t('audit.chainsEmpty')) + '</div>';
    _renderPager('activityPager', 'chains', 0, 1, 0);
    return;
  }
  const billingCfg = (snap && snap.billing) || {};
  const brainBill = ((snap && snap.stats) || {}).brain_billing || billingCfg.brain || 'api';
  const isQuotaFirst = brainBill === 'subscription' || brainBill === 'free';
  const rows = pageChains.map(function (c, i) {
    const gIdx = offset + i;
    const flow = (c.stages || []).map(function (s) { return '<span class="pill">' + esc(s) + '</span>'; }).join('<span class="chain-arrow">→</span>');
    const flags = (c.stall_steps ? '<span class="pill st-stall_detected">' + esc(t('funnel.stall')) + ': ' + c.stall_steps + '</span>' : '') +
      (c.low_roi_steps ? '<span class="pill st-partial_timeout">' + esc(t('kpi.lowRoi')) + ': ' + c.low_roi_steps + '</span>' : '');
    const costTxt = isQuotaFirst ? (fmtTok(c.total_shielded_tokens) + ' ' + t('funnel.shielded')) : fmtUsd(c.total_cost_usd);
    return '<tr class="row-click" tabindex="0" data-act="open-chain" data-cidx="' + gIdx + '">' +
      '<td class="mono nowrap">' + esc(c.chain_id) + '</td>' +
      '<td class="trunc-cell" title="' + esc(c.cwd_name || '-') + '">' + esc(c.cwd_name || '-') + '</td>' +
      '<td><div class="chain-flow">' + flow + flags + '</div></td>' +
      '<td class="mono num nowrap">' + (c.steps_count || 0) + '</td>' +
      '<td class="mono num nowrap">' + fmtMs(c.total_duration_ms) + '</td>' +
      '<td class="mono num nowrap">' + fmtTok(c.total_tokens) + ' · ' + fmtTok(c.total_shielded_tokens) + '</td>' +
      '<td class="mono num nowrap">' + esc(costTxt) + '</td>' +
      '</tr>';
  }).join('');
  body.innerHTML = '<table><thead><tr><th>' + esc(t('audit.chainId')) + '</th><th>' + esc(t('audit.repo')) + '</th><th>' + esc(t('audit.chainStages')) + '</th><th>' + esc(t('audit.chainSteps')) + '</th><th>' + esc(t('audit.durTurns')) + '</th><th>' + esc(t('audit.cacheShielded')) + '</th><th>' + esc(t('audit.cost')) + '</th></tr></thead><tbody>' + rows + '</tbody></table>';
  _renderPager('activityPager', 'chains', chains.length, pages.chains, 0);
}

function openChainRow(el) {
  const i = Number(el.dataset.cidx);
  const c = filteredChains[i];
  if (!c) return;
  drawerState = { kind: 'chain', data: c };
  showDrawer();
}

function renderEvents(force) {
  const q = (state.q || '').toLowerCase();
  const rawEvs = (snap && snap.events) || [];
  const evs = rawEvs.filter(function (e) {
    if (state.repo && e.cwd_name !== state.repo) return false;
    if (state.scene && e.scene !== state.scene) return false;
    if (state.backend && e.backend !== state.backend) return false;
    if (state.outcome === '__guardrail__') {
      if (e.event !== 'guardrail') return false;
    } else if (state.outcome && e.outcome !== state.outcome) {
      return false;
    }
    if (q) {
      const hay = [e.cwd_name, e.scene, e.backend, e.model, e.outcome, e.event, e.message, e.error].join(' ').toLowerCase();
      if (hay.indexOf(q) < 0) return false;
    }
    return true;
  });
  filteredEvents = evs;
  const totalPages = Math.max(1, Math.ceil(evs.length / PAGE_SIZE));
  if (pages.events > totalPages) pages.events = totalPages;
  if (pages.events < 1) pages.events = 1;

  const offset = (pages.events - 1) * PAGE_SIZE;
  const pageEvs = filteredEvents.slice(offset, offset + PAGE_SIZE);
  const eSig = pageEvs.map(function (e) { return [e.ts, e.outcome, e.duration_ms, e.message || '']; });
  if (!_changed('events_tbl', { lang: lang, p: pages.events, st: [state.repo, state.scene, state.backend, state.outcome, q], n: evs.length, rows: eSig }) && !force) return;
  const body = document.getElementById('eventsBody');
  const totalWindow = Number((snap && snap.total_events != null) ? snap.total_events : rawEvs.length);
  const hasFilters = !!(state.repo || state.scene || state.backend || state.outcome || q);
  if (!filteredEvents.length) {
    body.innerHTML = '<div class="empty">' + esc(t('audit.empty')) + '</div>';
    _renderPager('activityPager', 'events', 0, 1, 0);
    return;
  }
  const rows = pageEvs.map(function (e, i) {
    const gIdx = offset + i;
    const tok = e.worker_tokens || {};
    const denom = (tok.input || 0) + (tok.cache_read || 0) + (tok.cache_write || 0);
    const cachePct = clampPct(e.cache_hit_pct != null ? e.cache_hit_pct : (denom ? ((tok.cache_read || 0) / denom) * 100 : 0));
    const msg = e.message || '';
    const isSoftGuard = e.outcome === 'blocked' || e.outcome === 'guardrail';
    const isHardErr = e.outcome === 'failed' || e.outcome === 'error' || e.outcome === 'timeout' || e.outcome === 'read_only_violation' || e.outcome === 'circuit_breaker_tripped' || e.outcome === 'config_error';
    const msgTone = isHardErr ? 'err' : (isSoftGuard ? 'warn' : 'muted');
    const msgCell = msg
      ? '<td class="msg-cell ' + msgTone + '" title="' + esc(msg) + '">' + esc(trunc(msg, 60)) + '</td>'
      : '<td class="muted">-</td>';
    const preExecBlock = e.outcome === 'circuit_breaker_tripped' || e.outcome === 'config_error' || e.outcome === 'max_rounds_exceeded';
    const isUnmetered = e.event === 'run' && (e.metered === false || (e.metered === undefined && !preExecBlock && !(Number(tok.total) > 0) && !(Number(e.worker_cost_usd) > 0)));
    const wastedRow = Number(e.wasted_usd || 0);
    const isNative = e.execution_mode === 'host_native' || String(e.backend || '').indexOf('native:') === 0;
    const wBill = e.worker_billing || (isNative ? 'subscription' : '');
    const billTag = (wBill === 'subscription' || wBill === 'free') ? ('<span class="pill">' + esc(billingLabel(wBill)) + '</span>') : '';
    const costInner = isUnmetered
      ? (billTag + '<span class="pill st-unmetered">' + esc(t('kpi.unmetered')) + '</span>')
      : (billTag + '<span class="nowrap">' + fmtUsd(e.worker_cost_usd) + (wastedRow > 0 ? ' <span class="warn" title="' + esc(t('kpi.wasted')) + '">(' + esc(t('kpi.wasted')) + ')</span>' : '') + '</span>');
    const nativePill = isNative ? '<span class="pill st-working">' + esc(t('kpi.native')) + '</span>' : '';
    const lowRoiPill = e.low_roi ? '<span class="pill st-partial_timeout">' + esc(t('kpi.lowRoi')) + '</span>' : '';
    const bmText = (e.backend || '-') + ' / ' + (e.model || '-');
    const fbMap = (snap && snap.feedback_applied) || {};
    const votes = (e.run_id && fbMap[e.run_id]) || [];
    const voteBadge = votes.map(function (v) { return '<span class="pill ' + (v === 'up' ? 'band-trusted' : 'band-degraded') + '">' + (v === 'up' ? '👍' : '👎') + '</span>'; }).join('');
    const msgCellTagged = msg
      ? '<td class="msg-cell ' + msgTone + '" data-label="' + esc(t('audit.message')) + '" title="' + esc(msg) + '">' + esc(trunc(msg, 60)) + '</td>'
      : '<td class="muted" data-label="' + esc(t('audit.message')) + '">-</td>';
    return '<tr class="row-click" tabindex="0" data-act="open-event" data-idx="' + gIdx + '">' +
      '<td class="mono num muted nowrap" data-label="' + esc(t('audit.time')) + '" title="' + esc(e.ts_iso || '') + '">' + esc(fmtLocalTs(e)) + '</td>' +
      '<td class="trunc-cell" data-label="' + esc(t('audit.repo')) + '" title="' + esc(e.cwd_name || '-') + '">' + esc(e.cwd_name || '-') + '</td>' +
      '<td data-label="' + esc(t('audit.scene')) + '"><div class="pill-group nowrap"><span class="pill">' + esc(e.scene || '-') + '</span>' + nativePill + '</div></td>' +
      '<td class="mono trunc-cell" data-label="' + esc(t('audit.backendModel')) + '" title="' + esc(bmText) + '">' + esc(bmText) + '</td>' +
      '<td data-label="' + esc(t('audit.outcome')) + '"><div class="pill-group nowrap"><span class="pill st-' + esc(e.outcome) + '">' + esc(statusLabel(e.outcome)) + '</span>' + lowRoiPill + voteBadge + '</div></td>' +
      '<td class="mono num nowrap" data-label="' + esc(t('audit.durTurns')) + '">' + fmtMs(e.duration_ms) + ' · T' + (Number(e.turns) || 0) + '</td>' +
      '<td class="mono num nowrap" data-label="' + esc(t('audit.cacheShielded')) + '">' + cachePct.toFixed(1) + '% · ' + fmtTok(e.shielded_tokens) + '</td>' +
      '<td class="mono num nowrap" data-label="' + esc(t('audit.cost')) + '"><div class="pill-group nowrap">' + costInner + '</div></td>' +
      msgCellTagged +
      '</tr>';
  }).join('');
  body.innerHTML = '<table class="mobile-cards"><thead><tr><th>' + esc(t('audit.time')) + '</th><th>' + esc(t('audit.repo')) + '</th><th>' + esc(t('audit.scene')) + '</th><th>' + esc(t('audit.backendModel')) + '</th><th>' + esc(t('audit.outcome')) + '</th><th>' + esc(t('audit.durTurns')) + '</th><th>' + esc(t('audit.cacheShielded')) + '</th><th>' + esc(t('audit.cost')) + '</th><th>' + esc(t('audit.message')) + '</th></tr></thead><tbody>' + rows + '</tbody></table>';
  _renderPager('activityPager', 'events', filteredEvents.length, pages.events, hasFilters ? 0 : totalWindow);
}

function openEventRow(el) {
  const i = Number(el.dataset.idx);
  const e = filteredEvents[i];
  if (!e) return;
  drawerState = { kind: 'event', data: e };
  showDrawer();
}

function openRecentRow(el) {
  const i = Number(el.dataset.ridx);
  const e = ((snap && snap.events) || [])[i];
  if (!e) return;
  drawerState = { kind: 'event', data: e };
  showDrawer();
}

async function openJobDetail(id) {
  let data = null;
  try { data = await api('/api/jobs/' + encodeURIComponent(id)); } catch (err) { data = { error: String(err) }; }
  drawerState = { kind: 'job', data: data || {} };
  showDrawer();
}

async function openTrace(name) {
  if (!name) return;
  selectedTraceName = name;
  let data = null;
  try { data = await api('/api/trace?name=' + encodeURIComponent(name)); } catch (err) { data = { name: name, error: String(err) }; }
  drawerState = { kind: 'trace', data: data || {} };
  showDrawer();
}
function onTracePick(name) { if (name) openTrace(name); }

function showDrawer() {
  closeAllMenus();
  hideTooltip();
  lastFocusedEl = document.activeElement;
  const dr = document.getElementById('detail-drawer');
  dr.classList.add('open');
  dr.setAttribute('aria-hidden', 'false');
  dr.setAttribute('aria-modal', 'true');
  document.getElementById('drawer-backdrop').classList.add('open');
  renderDrawer();
  const cb = document.getElementById('drawer-close');
  if (cb && cb.focus) cb.focus();
}
function closeDrawer() {
  const dr = document.getElementById('detail-drawer');
  if (!dr || !dr.classList.contains('open')) return;
  dr.classList.remove('open');
  dr.setAttribute('aria-hidden', 'true');
  dr.setAttribute('aria-modal', 'false');
  document.getElementById('drawer-backdrop').classList.remove('open');
  if (lastFocusedEl && typeof lastFocusedEl.focus === 'function') {
    try { lastFocusedEl.focus(); } catch (e) {}
  }
  lastFocusedEl = null;
}

function kv(k, v) {
  return '<div class="kv"><span class="k">' + esc(k) + '</span><span class="v">' + esc(v) + '</span></div>';
}
function turnBars(items) {
  if (!items || !items.length) return '';
  const max = Math.max.apply(null, [1].concat(items.map(function (b) { return Number(b.ms) || 0; })));
  return '<div class="turn-bars">' + items.map(function (b) {
    const h = Math.max(8, Math.round(((Number(b.ms) || 0) / max) * 100));
    return '<div class="tbar" style="height:' + h + '%" title="' + esc(b.turn) + ': ' + esc(fmtMs(b.ms)) + '"></div>';
  }).join('') + '</div>';
}
function codeBoxHtml(titleText, copyText, copyLabelKey) {
  const lbl = t(copyLabelKey || 'plugins.copy');
  return '<div class="code-box"><div class="code-box-head"><span class="mono">' + esc(titleText) + '</span>' +
    '<button type="button" class="btn-sm" data-act="copy-text" data-copy-text="' + esc(copyText) + '" data-orig-label="' + esc(lbl) + '">' + esc(lbl) + '</button>' +
    '</div><pre class="mono">' + esc(copyText) + '</pre></div>';
}
function eventDetailHtml(e) {
  const wt = e.worker_tokens || {};
  const denom = (wt.input || 0) + (wt.cache_read || 0) + (wt.cache_write || 0);
  const cache = clampPct(e.cache_hit_pct != null ? e.cache_hit_pct : (denom ? ((wt.cache_read || 0) / denom) * 100 : 0));
  const ts = e.ts_iso || (e.ts ? new Date(e.ts * 1000).toLocaleString() : '-');
  const msg = e.message || '';
  const guard = (e.event === 'guardrail' || !!msg)
    ? '<div class="guard-block"><div class="guard-title">' + esc(t('drawer.guardrail')) + '</div><div class="guard-msg">' + esc(msg || e.event || '') + '</div></div>'
    : '';
  const rawJson = JSON.stringify(e, null, 2);
  const fbMap = (snap && snap.feedback_applied) || {};
  const votes = (e.run_id && fbMap[e.run_id]) || [];
  const upCls = votes.indexOf('up') !== -1 ? ' voted-up' : '';
  const downCls = votes.indexOf('down') !== -1 ? ' voted-down' : '';
  const fbBar = e.run_id
    ? '<div class="fb-bar"><span>' + esc(t('feedback.prompt')) + '</span><div class="controls">' +
      '<button type="button" class="fb-btn' + upCls + '" data-act="vote-feedback" data-dir="up" data-run-id="' + esc(e.run_id) + '" data-target-key="' + esc(e.target_key || '') + '" data-scene="' + esc(e.scene || '') + '" data-gray="' + (e.is_gray ? '1' : '0') + '">👍 ' + esc(t('feedback.up')) + '</button>' +
      '<button type="button" class="fb-btn' + downCls + '" data-act="vote-feedback" data-dir="down" data-run-id="' + esc(e.run_id) + '" data-target-key="' + esc(e.target_key || '') + '" data-scene="' + esc(e.scene || '') + '" data-gray="' + (e.is_gray ? '1' : '0') + '">👎 ' + esc(t('feedback.down')) + '</button>' +
      '</div></div>'
    : '';
  const cacheTokTxt = fmtTok(wt.cache_read || 0) + ' / ' + fmtTok(wt.cache_write || 0);
  const obsTxt = e.resolved_model
    ? (e.resolved_model + (e.resolved_model_observable === false ? ' (' + t('models.opaque') + ')' : ''))
    : (e.resolved_model_observable === false ? t('models.opaque') : '');
  return '<div class="drawer-sub mono muted">' + esc(t('drawer.eventDetail')) + '</div>' + fbBar + guard +
    '<div class="kv-list">' +
    kv(t('drawer.timestamp'), ts) +
    (e.run_id ? kv(t('drawer.runId'), e.run_id) : '') +
    kv(t('drawer.repo'), e.cwd_name || '-') +
    kv(t('drawer.scene'), e.scene || '-') +
    kv(t('drawer.backend'), e.backend || '-') +
    kv(t('drawer.model'), e.model || '-') +
    (e.thinking ? kv(t('drawer.thinking'), String(e.thinking)) : '') +
    (e.group_id ? kv(t('drawer.routeGroup'), 'group:' + e.group_id) : '') +
    (obsTxt ? kv(t('drawer.observable'), obsTxt) : '') +
    (e.is_gray ? kv(t('drawer.grayZone'), 'true') : '') +
    (e.target_key ? kv(t('drawer.targetKey'), e.target_key) : '') +
    kv(t('drawer.duration'), fmtMs(e.duration_ms)) +
    kv(t('drawer.turns'), String(e.turns || 0)) +
    kv(t('drawer.shielded'), fmtTok(e.shielded_tokens)) +
    kv(t('drawer.cost'), fmtUsd(e.worker_cost_usd)) +
    (Number(e.wasted_usd || 0) > 0 ? kv(t('drawer.wasted'), fmtUsd(e.wasted_usd)) : '') +
    kv(t('drawer.telemetry'), (e.metered === false ? t('drawer.unmetered') : t('drawer.metered'))) +
    kv(t('drawer.cacheHit'), cache.toFixed(1) + '%') +
    kv(t('drawer.cacheTokens'), cacheTokTxt) +
    kv(t('drawer.status'), statusLabel(e.outcome || '-')) +
    '</div><details class="raw-details"><summary>' + esc(t('drawer.rawJson')) + '</summary>' +
    codeBoxHtml('event.json', rawJson, 'drawer.copyJson') + '</details>';
}
function jobDetailHtml(d) {
  const res = d.result || {};
  const text = res.brain_text || d.partial_text || d.error || '';
  const durs = Array.isArray(res.turn_durations_ms) ? res.turn_durations_ms : [];
  const bars = turnBars(durs.map(function (ms, i) { return { turn: 'T' + (i + 1), ms: ms }; }));
  const traceName = d.trace_path ? String(d.trace_path).split(/[\\/]/).pop() : '';
  const traceBtn = traceName
    ? '<button type="button" style="margin-top:8px;" data-act="open-trace" data-trace="' + esc(traceName) + '">' + esc(t('drawer.loadTrace')) + '</button>'
    : '<div class="muted" style="margin-top:8px;">' + esc(t('drawer.noTrace')) + '</div>';
  return '<div class="drawer-sub mono muted">' + esc(t('drawer.jobDetail')) + ' · ' + esc(statusLabel(d.status || '-')) + '</div>' +
    codeBoxHtml(t('drawer.brief'), text || '-', 'drawer.copyBrief') +
    '<h3>' + esc(t('drawer.turnDurations')) + '</h3>' + (bars || '<div class="muted">-</div>') + traceBtn;
}
function traceDetailHtml(d) {
  const bars = turnBars(d.turn_bars || []);
  return '<div class="drawer-sub mono muted">' + esc(t('drawer.traceCard')) + ' · ' + esc(d.name || '') + '</div>' + bars +
    codeBoxHtml(d.name || 'trace.md', d.content || d.error || '', 'drawer.copyTrace');
}
function chainDetailHtml(c) {
  const steps = Array.isArray(c.steps) ? c.steps : [];
  const rows = steps.map(function (s, idx) {
    return '<tr><td class="mono num">' + (idx + 1) + '</td>' +
      '<td><span class="pill">' + esc(s.scene || '-') + '</span></td>' +
      '<td class="mono">' + esc(s.backend || '-') + '/' + esc(s.model || '-') + '</td>' +
      '<td><span class="pill st-' + esc(s.outcome) + '">' + esc(statusLabel(s.outcome)) + '</span></td>' +
      '<td class="mono num nowrap">' + fmtMs(s.duration_ms) + '</td>' +
      '<td class="mono num nowrap">' + fmtTok(s.shielded_tokens) + '</td></tr>';
  }).join('');
  return '<div class="drawer-sub mono muted">' + esc(t('drawer.chainDetail')) + ' · ' + esc(c.chain_id || '-') + '</div>' +
    '<div class="kv-list">' +
    kv(t('drawer.repo'), c.cwd_name || '-') +
    kv(t('audit.chainSteps'), String(c.steps_count || steps.length)) +
    kv(t('drawer.duration'), fmtMs(c.total_duration_ms)) +
    kv(t('drawer.shielded'), fmtTok(c.total_shielded_tokens)) +
    kv(t('drawer.cost'), fmtUsd(c.total_cost_usd)) +
    '</div><h3>' + esc(t('drawer.chainStages')) + '</h3>' +
    '<table><thead><tr><th>#</th><th>' + esc(t('audit.scene')) + '</th><th>' + esc(t('audit.backendModel')) + '</th><th>' + esc(t('audit.outcome')) + '</th><th>' + esc(t('drawer.duration')) + '</th><th>' + esc(t('drawer.shielded')) + '</th></tr></thead><tbody>' + rows + '</tbody></table>';
}

function _el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = String(text);
  return n;
}

function _appendInlineCode(parent, rawText) {
  const parts = String(rawText || '').split(/`([^`]+)`/g);
  for (let i = 0; i < parts.length; i++) {
    if (i % 2 === 1) parent.appendChild(_el('code', 'inline-code', parts[i]));
    else if (parts[i]) parent.appendChild(document.createTextNode(parts[i]));
  }
}

function _buildChevronSvg() {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 12 12');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.8');
  svg.setAttribute('aria-hidden', 'true');
  const p = document.createElementNS(ns, 'path');
  p.setAttribute('d', 'M2.5 4.25L6 7.75L9.5 4.25');
  p.setAttribute('stroke-linecap', 'round');
  p.setAttribute('stroke-linejoin', 'round');
  svg.appendChild(p);
  return svg;
}

function _buildCustomSelect(menuId, fallbackLabel, options, selectedVal, itemAct, alignRight) {
  const wrap = _el('div', 'ao-select' + (alignRight ? ' align-right' : '') + (openMenuId === menuId ? ' open' : ''));
  wrap.dataset.menuId = menuId;

  const matched = options.find(function (o) { return o.value === selectedVal && selectedVal !== ''; });
  const trig = _el('button', 'ao-select-trigger' + (matched ? ' has-val' : ''));
  trig.type = 'button';
  trig.setAttribute('aria-haspopup', 'listbox');
  trig.setAttribute('aria-expanded', openMenuId === menuId ? 'true' : 'false');
  trig.dataset.act = 'toggle-menu';
  trig.dataset.menuId = menuId;
  trig.appendChild(_el('span', 'ao-select-label', matched ? matched.label : fallbackLabel));
  const caret = _el('span', 'ao-select-caret');
  caret.appendChild(_buildChevronSvg());
  trig.appendChild(caret);
  wrap.appendChild(trig);

  const menu = _el('div', 'ao-menu');
  menu.setAttribute('role', 'listbox');
  if (!options.length) {
    menu.appendChild(_el('div', 'ao-opt-empty', t('audit.noTraces')));
  } else {
    options.forEach(function (opt) {
      const isSel = opt.value === selectedVal && (opt.value !== '' || itemAct === 'select-filter');
      const b = _el('button', 'ao-opt' + (isSel ? ' selected' : ''));
      b.type = 'button';
      b.setAttribute('role', 'option');
      b.setAttribute('aria-selected', isSel ? 'true' : 'false');
      b.dataset.act = itemAct;
      b.dataset.menuId = menuId;
      b.dataset.val = opt.value;
      b.appendChild(_el('span', 'ao-opt-text', opt.label));
      if (isSel) b.appendChild(_el('span', 'ao-opt-check', '✓'));
      menu.appendChild(b);
    });
  }
  wrap.appendChild(menu);
  return wrap;
}

function showToast(msg, kind) {
  const el = document.getElementById('ao-toast');
  if (!el) return;
  el.textContent = String(msg || '');
  el.className = 'toast show' + (kind === 'ok' ? ' ok' : (kind === 'err' ? ' err' : ''));
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(function () { el.classList.remove('show'); }, 2600);
}

function _buildSwitchBtn(enabled, act, datasetMap) {
  const btn = _el('button', 'switch-btn' + (enabled ? ' is-on' : ''));
  btn.type = 'button';
  btn.setAttribute('role', 'switch');
  btn.setAttribute('aria-checked', enabled ? 'true' : 'false');
  btn.dataset.act = act;
  Object.keys(datasetMap || {}).forEach(function (k) { btn.dataset[k] = datasetMap[k]; });
  const track = _el('span', 'switch-track');
  track.appendChild(_el('span', 'switch-knob'));
  btn.appendChild(track);
  btn.appendChild(_el('span', '', enabled ? t('plugins.enable') : t('plugins.disable')));
  return btn;
}

function _pluginDisplayName(p) {
  const n = p && p.name;
  if (n && typeof n === 'object') {
    if (lang === 'zh' && n.zh) return String(n.zh);
    if (n.en) return String(n.en);
  }
  return String((p && p.id) || '-');
}

function _pluginSummary(p) {
  const s = p && p.summary;
  if (s && typeof s === 'object') {
    if (lang === 'zh' && s.zh) return String(s.zh);
    if (s.en) return String(s.en);
  }
  return '';
}

function renderPluginDrawer(box, p) {
  box.textContent = '';
  box.appendChild(_el('div', 'drawer-sub mono muted', t('plugins.drawerTitle') + ' · ' + (p.id || '-')));
  const kvWrap = _el('div', 'kv-list');
  const pairs = [
    [t('plugins.field.id'), p.id || '-'],
    [t('plugins.field.origin'), p.origin || '-'],
    [t('plugins.field.kind'), (p.kind || '-') + ' / ' + (p.subtype || '-')],
    [t('plugins.field.version'), p.version || '-'],
    [t('plugins.field.health'), statusLabel(p.health || 'ready')],
    [t('plugins.field.trustTier'), p.trust_tier || '-'],
    [t('plugins.field.transport'), p.transport_type || '-'],
    [t('plugins.field.sha256'), p.tree_sha256 || 'builtin'],
  ];
  if (p.health_detail) pairs.push([t('plugins.field.detail'), p.health_detail]);
  pairs.forEach(function (pair) {
    const row = _el('div', 'kv');
    row.appendChild(_el('div', 'k', pair[0]));
    row.appendChild(_el('div', 'v', pair[1]));
    kvWrap.appendChild(row);
  });
  box.appendChild(kvWrap);

  const sumText = _pluginSummary(p);
  if (sumText) {
    box.appendChild(_el('p', 'muted', sumText));
  }

  box.appendChild(_el('h3', '', t('plugins.drawerPermissions')));
  box.appendChild(_el('pre', 'mono', JSON.stringify(p.permissions || {}, null, 2)));

  box.appendChild(_el('h3', '', t('plugins.drawerTelemetry')));
  if (p.local_score && p.local_score.score != null) {
    box.appendChild(_el('pre', 'mono', JSON.stringify(p.local_score, null, 2)));
  } else {
    const nsEl = _el('div', 'muted');
    _appendInlineCode(nsEl, t('plugins.drawerNoScore'));
    box.appendChild(nsEl);
  }

  box.appendChild(_el('h3', '', t('plugins.drawerCliTitle')));
  box.appendChild(_el('div', 'muted', t('plugins.drawerCliNote')));
  const cliLines = [p.cli_manage_cmd || ('offload.py plugin info ' + p.id)];
  if (p.cli_remove_cmd) cliLines.push(p.cli_remove_cmd, p.cli_remove_cmd + ' --purge-data');
  const cb = _el('div', 'code-box');
  const ch = _el('div', 'code-box-head');
  ch.appendChild(_el('span', 'mono', 'CLI'));
  const cpBtn = _el('button', 'btn-sm', t('plugins.copy'));
  cpBtn.type = 'button';
  cpBtn.dataset.act = 'copy-text';
  cpBtn.dataset.copyText = cliLines[0];
  cpBtn.dataset.origLabel = t('plugins.copy');
  ch.appendChild(cpBtn);
  cb.appendChild(ch);
  cb.appendChild(_el('pre', 'mono', cliLines.join('\n')));
  box.appendChild(cb);
}

function renderCliGuideDrawer(box) {
  box.textContent = '';
  box.appendChild(_el('div', 'drawer-sub mono muted', t('plugins.drawerCliTitle')));
  box.appendChild(_el('p', 'muted', t('plugins.drawerCliNote')));
  const cmds = [
    'offload.py plugin refresh',
    'offload.py plugin search --billing free-quota',
    'offload.py plugin add <registry-id | ./local-dir>',
    'offload.py plugin dump',
  ].join('\n');
  const cb = _el('div', 'code-box');
  const ch = _el('div', 'code-box-head');
  ch.appendChild(_el('span', 'mono', 'CLI'));
  const cpBtn = _el('button', 'btn-sm', t('plugins.copy'));
  cpBtn.type = 'button';
  cpBtn.dataset.act = 'copy-text';
  cpBtn.dataset.copyText = cmds;
  cpBtn.dataset.origLabel = t('plugins.copy');
  ch.appendChild(cpBtn);
  cb.appendChild(ch);
  cb.appendChild(_el('pre', 'mono', cmds));
  box.appendChild(cb);
}

function openPluginDetail(pid) {
  const pc = (snap && snap.plugins_center) || {};
  const list = Array.isArray(pc.plugins) ? pc.plugins : [];
  const found = list.find(function (x) { return x.id === pid; });
  if (!found) return;
  drawerState = { kind: 'plugin', data: found };
  showDrawer();
}

function openCliGuide() {
  drawerState = { kind: 'cli_guide', data: {} };
  showDrawer();
}

async function togglePluginState(pid, nextEnabled, btn) {
  const errEl = document.getElementById('pluginsError');
  if (errEl) { errEl.style.display = 'none'; errEl.textContent = ''; }
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/plugins/toggle', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: pid, enabled: !!nextEnabled }),
    });
    if (!res || !res.ok) {
      const msg = t('plugins.toggleBlocked') + ': ' + ((res && res.error) || 'error');
      if (errEl) { errEl.textContent = msg; errEl.style.display = 'block'; }
      showToast(msg, 'err');
      return;
    }
    showToast(t('toast.pluginUpdated'), 'ok');
    _clearSigs();
    await refresh(false);
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function _syncPresetUi(activePreset) {
  const sel = document.getElementById('pluginPreset');
  if (sel && activePreset) sel.value = activePreset;
  document.querySelectorAll('#presetSeg button[data-preset]').forEach(function (b) {
    const on = b.dataset.preset === activePreset;
    b.classList.toggle('active', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}

function requestPluginPreset(presetName) {
  const pc = (snap && snap.plugins_center) || {};
  if (!presetName || presetName === pc.preset) {
    cancelPluginPreset();
    return;
  }
  pendingPreset = presetName;
  _syncPresetUi(presetName);
  const bar = document.getElementById('presetConfirmBar');
  if (!bar) return;
  bar.textContent = '';
  bar.classList.remove('tab-hidden');
  bar.appendChild(_el('span', '', t('plugins.presetConfirm') + ': ' + t('plugins.preset.' + presetName) + ' (' + presetName + ')'));
  const ctrls = _el('div', 'controls');
  const okBtn = _el('button', 'btn-sm primary', t('plugins.presetConfirm'));
  okBtn.type = 'button';
  okBtn.dataset.act = 'confirm-preset';
  const cancelBtn = _el('button', 'btn-sm', t('plugins.presetCancel'));
  cancelBtn.type = 'button';
  cancelBtn.dataset.act = 'cancel-preset';
  ctrls.appendChild(okBtn);
  ctrls.appendChild(cancelBtn);
  bar.appendChild(ctrls);
}

function cancelPluginPreset() {
  pendingPreset = '';
  const bar = document.getElementById('presetConfirmBar');
  if (bar) { bar.textContent = ''; bar.classList.add('tab-hidden'); }
  const pc = (snap && snap.plugins_center) || {};
  if (pc.preset) _syncPresetUi(pc.preset);
}

async function confirmPluginPreset(btn) {
  const presetName = pendingPreset;
  if (!presetName) return;
  const errEl = document.getElementById('pluginsError');
  if (errEl) { errEl.style.display = 'none'; errEl.textContent = ''; }
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/plugins/preset', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ preset: presetName }),
    });
    if (!res || !res.ok) {
      const msg = String((res && res.error) || 'error');
      if (errEl) { errEl.textContent = msg; errEl.style.display = 'block'; }
      showToast(msg, 'err');
      cancelPluginPreset();
      return;
    }
    pendingPreset = '';
    const bar = document.getElementById('presetConfirmBar');
    if (bar) { bar.textContent = ''; bar.classList.add('tab-hidden'); }
    showToast(t('toast.presetApplied'), 'ok');
    _clearSigs();
    await refresh(false);
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
    cancelPluginPreset();
  } finally {
    if (btn) btn.disabled = false;
  }
}

function _pluginGlyphCode(p) {
  if (p.subtype === 'personal-agent') return 'PA';
  if (p.subtype === 'gateway-bridge') return 'BR';
  if (p.kind === 'connector') return 'CLI';
  if (p.kind === 'role') return 'RL';
  if (p.kind === 'host') return 'HS';
  return 'PK';
}

function _buildPluginTable(items) {
  const wrap = _el('div', 'table-scroll');
  const tbl = _el('table');
  const thead = _el('thead');
  const hr = _el('tr');
  [t('plugins.colName'), t('plugins.colToggle'), t('plugins.colHealth'), t('plugins.colActions')].forEach(function (lbl) {
    hr.appendChild(_el('th', '', lbl));
  });
  thead.appendChild(hr);
  tbl.appendChild(thead);

  const tbody = _el('tbody');
  items.forEach(function (p) {
    const tr = _el('tr');
    const tdName = _el('td');
    const idWrap = _el('div', 'plug-id-wrap');
    const gCode = _pluginGlyphCode(p);
    const glyph = _el('span', 'plug-glyph', gCode);
    glyph.dataset.g = gCode;
    idWrap.appendChild(glyph);
    const txtBox = _el('div', '');
    txtBox.appendChild(_el('div', '', _pluginDisplayName(p)));
    txtBox.appendChild(_el('div', 'muted mono', (p.id || '-') + ' · ' + (p.kind || '-') + '/' + (p.subtype || '-')));
    idWrap.appendChild(txtBox);
    tdName.appendChild(idWrap);
    tr.appendChild(tdName);

    const tdToggle = _el('td');
    tdToggle.appendChild(_buildSwitchBtn(!!p.enabled, 'toggle-plugin', { pluginId: p.id, nextEnabled: p.enabled ? '0' : '1' }));
    tr.appendChild(tdToggle);

    const tdHealth = _el('td');
    const h = p.health || 'ready';
    const pill = _el('span', 'pill st-' + h, statusLabel(h));
    if (p.health_detail) pill.title = String(p.health_detail);
    tdHealth.appendChild(pill);
    tr.appendChild(tdHealth);

    const tdAct = _el('td');
    const ibtn = _el('button', 'btn-sm', t('plugins.inspect'));
    ibtn.type = 'button';
    ibtn.dataset.act = 'open-plugin';
    ibtn.dataset.pluginId = p.id;
    tdAct.appendChild(ibtn);
    tr.appendChild(tdAct);

    tbody.appendChild(tr);
  });
  tbl.appendChild(tbody);
  wrap.appendChild(tbl);
  return wrap;
}

function renderPlugins(force) {
  const pc = (snap && snap.plugins_center) || {};
  const banner = document.getElementById('pluginsBanner');
  const body = document.getElementById('pluginsBody');
  if (pc.preset && !pendingPreset) _syncPresetUi(pc.preset);

  const q = (state.pluginsQ || '').toLowerCase();
  const kindF = state.pluginsKind || '';
  const allRaw = Array.isArray(pc.plugins) ? pc.plugins : [];

  // Build Filter Chips with live counts (computed over search-filtered items)
  const searchMatched = allRaw.filter(function (p) {
    if (!q) return true;
    const hay = [p.id, _pluginDisplayName(p), _pluginSummary(p), p.kind, p.subtype, p.origin].join(' ').toLowerCase();
    return hay.indexOf(q) >= 0;
  });
  const kindCounts = { '': searchMatched.length, connector: 0, role: 0, pack: 0, host: 0 };
  searchMatched.forEach(function (p) {
    if (kindCounts[p.kind] != null) kindCounts[p.kind]++;
  });

  const all = searchMatched.filter(function (p) { return !kindF || p.kind === kindF; });
  const externals = all.filter(function (p) { return p.origin !== 'builtin'; });
  const builtins = all.filter(function (p) { return p.origin === 'builtin'; });
  const totalPages = Math.max(1, Math.ceil(builtins.length / PAGE_SIZE));
  if (pages.plugins > totalPages) pages.plugins = totalPages;
  if (pages.plugins < 1) pages.plugins = 1;

  if (!_changed('plugins', { lang: lang, preset: pc.preset, cache: pc.registry_cache, q: q, kind: kindF, p: pages.plugins, counts: kindCounts, rows: all.map(function (x) { return [x.id, x.enabled, x.health]; }) }) && !force) return;

  const chipsHost = document.getElementById('pluginKindChips');
  if (chipsHost) {
    chipsHost.textContent = '';
    [
      ['', 'plugins.kindAll'],
      ['connector', 'plugins.kindConnector'],
      ['role', 'plugins.kindRole'],
      ['pack', 'plugins.kindPack'],
      ['host', 'plugins.kindHost'],
    ].forEach(function (pair) {
      const k = pair[0];
      const chip = _el('button', 'chip-btn' + (kindF === k ? ' active' : ''));
      chip.type = 'button';
      chip.setAttribute('aria-pressed', kindF === k ? 'true' : 'false');
      chip.dataset.act = 'set-plugin-kind';
      chip.dataset.kind = k;
      chip.appendChild(_el('span', '', t(pair[1])));
      chip.appendChild(_el('span', 'chip-cnt', String(kindCounts[k] || 0)));
      chipsHost.appendChild(chip);
    });
  }

  if (banner) {
    banner.textContent = '';
    const cache = pc.registry_cache || {};
    const span = _el('span', '');
    if (cache.exists && cache.source === 'bundled') {
      _appendInlineCode(span, t('plugins.cacheBundled') + ' (' + (cache.entry_count || 0) + ')');
    } else if (cache.exists && cache.fetched_at) {
      span.className = 'mono';
      span.textContent = t('plugins.cacheOffline') + ': ' + cache.fetched_at + ' (' + (cache.entry_count || 0) + ')';
    } else {
      _appendInlineCode(span, t('plugins.cacheMissing'));
    }
    banner.appendChild(span);
  }
  if (!body) return;
  body.textContent = '';

  const hasFilter = !!(q || kindF);
  if (externals.length) {
    body.appendChild(_el('h3', '', t('plugins.externalGroup') + ' (' + externals.length + ')'));
    body.appendChild(_buildPluginTable(externals));
  } else {
    const extStrip = _el('div', 'ext-empty-strip');
    extStrip.appendChild(_el('span', '', t('plugins.externalGroup') + ' (0) · ' + (hasFilter ? t('plugins.noMatch') : t('plugins.noExternal'))));
    body.appendChild(extStrip);
  }

  body.appendChild(_el('h3', '', t('plugins.builtinGroup') + ' (' + builtins.length + ')'));
  if (builtins.length) {
    const offset = (pages.plugins - 1) * PAGE_SIZE;
    body.appendChild(_buildPluginTable(builtins.slice(offset, offset + PAGE_SIZE)));
    _renderPager('pluginsPager', 'plugins', builtins.length, pages.plugins, 0);
  } else {
    body.appendChild(_el('div', 'empty', t('plugins.noMatch')));
    _renderPager('pluginsPager', 'plugins', 0, 1, 0);
  }
}

let armedStopUi = false;
let armedStopUiTimer = null;

function clearArmedStopUi() {
  armedStopUi = false;
  if (armedStopUiTimer) { clearTimeout(armedStopUiTimer); armedStopUiTimer = null; }
  const b = document.getElementById('stopUiSvcBtn');
  if (b) { b.classList.remove('armed'); b.textContent = t('uiSvc.stopBtn'); }
}

function renderUiService(force) {
  const host = document.getElementById('uiServiceBody');
  if (!host) return;
  const svc = (snap && snap.ui_service) || {};
  const autoStart = svc.auto_start !== false;
  const idleMin = Number(svc.idle_shutdown_min || 0);
  if (!_changed('ui_svc', { lang: lang, a: autoStart, i: idleMin, pid: svc.pid }) && !force) return;
  clearArmedStopUi();
  host.textContent = '';

  const box = _el('div', 'upd-policy');
  const head = _el('div', 'upd-row');
  head.appendChild(_el('strong', '', t('uiSvc.title')));
  const stBadge = _el('span', 'badge ver-badge', t('uiSvc.statusRunning') + (svc.pid ? (' · PID ' + svc.pid) : ''));
  head.appendChild(stBadge);
  box.appendChild(head);

  const autoRow = _el('div', 'upd-row');
  const autoLeft = _el('div', '');
  autoLeft.appendChild(_el('div', '', t('uiSvc.autoStart')));
  autoLeft.appendChild(_el('div', 'upd-msg', t('uiSvc.autoStartHint')));
  autoRow.appendChild(autoLeft);
  autoRow.appendChild(_buildSwitchBtn(autoStart, 'toggle-ui-autostart', { nextEnabled: autoStart ? '0' : '1' }));
  box.appendChild(autoRow);

  const idleRow = _el('div', 'upd-row');
  idleRow.appendChild(_el('span', 'muted', t('uiSvc.idleLabel')));
  const seg = _el('div', 'seg-group');
  [
    { v: 0, key: 'uiSvc.idleAlways' },
    { v: 30, key: 'uiSvc.idle30' },
    { v: 60, key: 'uiSvc.idle60' },
  ].forEach(function (opt) {
    const b = _el('button', 'seg-btn' + (idleMin === opt.v ? ' active' : ''), t(opt.key));
    b.type = 'button';
    b.dataset.act = 'set-ui-idle';
    b.dataset.idleMin = String(opt.v);
    seg.appendChild(b);
  });
  idleRow.appendChild(seg);
  box.appendChild(idleRow);

  const actRow = _el('div', 'upd-row');
  const cliNote = _el('span', 'upd-msg');
  cliNote.appendChild(_el('code', 'inline-code', 'offload.py ui on | off | stop'));
  actRow.appendChild(cliNote);
  const stopBtn = _el('button', 'btn-sm danger', t('uiSvc.stopBtn'));
  stopBtn.id = 'stopUiSvcBtn';
  stopBtn.type = 'button';
  stopBtn.dataset.act = 'stop-ui-service';
  actRow.appendChild(stopBtn);
  box.appendChild(actRow);

  host.appendChild(box);
}

async function saveUiPrefs(patch, btn) {
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/ui/prefs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch || {}),
    });
    if (!res || !res.ok) {
      showToast(t('update.saveFailed') + ': ' + String((res && res.error) || 'error'), 'err');
      return;
    }
    if (snap && res.ui) {
      snap.ui_service = Object.assign({}, snap.ui_service || {}, res.ui);
    }
    _clearSigs();
    renderUiService(true);
    showToast(t('uiSvc.savedToast'), 'ok');
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function stopUiService(btn) {
  if (!armedStopUi) {
    armedStopUi = true;
    if (btn) { btn.classList.add('armed'); btn.textContent = t('uiSvc.stopConfirm'); }
    armedStopUiTimer = setTimeout(clearArmedStopUi, 4000);
    return;
  }
  clearArmedStopUi();
  if (btn) btn.disabled = true;
  try {
    const box = document.getElementById('autoPoll');
    if (box) box.checked = false;
    await api('/api/ui/stop', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    });
    showToast(t('uiSvc.stoppedToast'), 'ok');
  } catch (err) {
    showToast(t('uiSvc.stoppedToast'), 'ok');
  }
}

function renderUpdatePolicy(force) {
  const host = document.getElementById('updatePolicyBody');
  if (!host) return;
  const upd = (snap && snap.update) || {};
  if (!_changed('upd_pol', { lang: lang, mode: upd.mode, pa: upd.plugins_auto_update, st: upd.status, v: upd.running_version }) && !force) return;
  host.textContent = '';
  const mode = upd.mode || 'notify';
  const pluginsAuto = upd.plugins_auto_update !== false;

  const box = _el('div', 'upd-policy');

  const head = _el('div', 'upd-row');
  head.appendChild(_el('strong', '', t('update.policyTitle')));
  const statusPill = _el('span', 'badge', t('update.lastStatus') + ': ' + statusLabel(upd.status || 'up_to_date') + ' · v' + String(upd.running_version || ''));
  head.appendChild(statusPill);
  box.appendChild(head);

  const modeRow = _el('div', 'upd-row');
  modeRow.appendChild(_el('span', 'muted', t('update.modeLabel')));
  const seg = _el('div', 'seg-group');
  [
    { id: 'auto', key: 'update.modeAuto' },
    { id: 'notify', key: 'update.modeNotify' },
    { id: 'off', key: 'update.modeOff' },
  ].forEach(function (opt) {
    const b = _el('button', 'seg-btn' + (mode === opt.id ? ' active' : ''), t(opt.key));
    b.type = 'button';
    b.dataset.act = 'set-update-mode';
    b.dataset.mode = opt.id;
    seg.appendChild(b);
  });
  modeRow.appendChild(seg);
  box.appendChild(modeRow);

  const plugRow = _el('div', 'upd-row');
  const plugLeft = _el('div', '');
  plugLeft.appendChild(_el('div', '', t('update.pluginsToggle')));
  plugLeft.appendChild(_el('div', 'upd-msg', t('update.pluginsHint')));
  plugRow.appendChild(plugLeft);
  plugRow.appendChild(_buildSwitchBtn(pluginsAuto && mode === 'auto', 'toggle-plugins-auto', { nextEnabled: pluginsAuto ? '0' : '1' }));
  box.appendChild(plugRow);

  const cliRow = _el('div', 'upd-row');
  const cliCmd = 'python3 scripts/offload.py update --apply';
  const cliLabel = _el('span', 'upd-msg');
  cliLabel.appendChild(document.createTextNode(t('update.cliApplyNote') + ' '));
  cliLabel.appendChild(_el('code', 'inline-code', cliCmd));
  cliRow.appendChild(cliLabel);
  const copyBtn = _el('button', 'btn-sm', t('plugins.copy'));
  copyBtn.type = 'button';
  copyBtn.dataset.act = 'copy-text';
  copyBtn.dataset.copyText = cliCmd;
  copyBtn.dataset.origLabel = t('plugins.copy');
  cliRow.appendChild(copyBtn);
  box.appendChild(cliRow);

  const msgEl = _el('div', 'upd-msg', '');
  msgEl.id = 'updatePolicyMsg';
  box.appendChild(msgEl);
  host.appendChild(box);
}

async function saveUpdatePrefs(patch, btn) {
  const msgEl = document.getElementById('updatePolicyMsg');
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/update/prefs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch || {}),
    });
    if (!res || !res.ok) {
      const em = t('update.saveFailed') + ': ' + String((res && res.error) || 'error');
      if (msgEl) msgEl.textContent = em;
      showToast(em, 'err');
      return;
    }
    showToast(t('update.saved'), 'ok');
    if (snap && res.update) {
      snap.update = res.update;
      renderUpdateBadge();
      renderUpdatePolicy(true);
    } else {
      await refresh(false);
    }
    const msgAfter = document.getElementById('updatePolicyMsg');
    if (msgAfter) msgAfter.textContent = t('update.saved');
  } catch (err) {
    const em = t('update.saveFailed') + ': ' + String(err);
    if (msgEl) msgEl.textContent = em;
    showToast(em, 'err');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function renderDrawer() {
  const box = document.getElementById('drawer-body');
  if (!drawerState) { box.textContent = ''; box.appendChild(_el('div', 'empty', t('drawer.empty'))); return; }
  if (drawerState.kind === 'plugin') { renderPluginDrawer(box, drawerState.data || {}); return; }
  if (drawerState.kind === 'cli_guide') { renderCliGuideDrawer(box); return; }
  if (drawerState.kind === 'event') box.innerHTML = eventDetailHtml(drawerState.data || {});
  else if (drawerState.kind === 'job') {
    const jd = drawerState.data || {};
    box.innerHTML = jobDetailHtml(jd);
    if (jd.status === 'needs_input' && jd.input_request) {
      box.prepend(_buildNeedsInputPauseCard(jd));
    }
  }
  else if (drawerState.kind === 'chain') box.innerHTML = chainDetailHtml(drawerState.data || {});
  else box.innerHTML = traceDetailHtml(drawerState.data || {});
}

/* === v2.9 Control Plane Renderers & Interactive Handlers (DOM-only, zero innerHTML) === */
let curBreakdown = 'model';
let curScoreFilter = 'all';
let curPluginsSub = 'plugins';
let discoveredCandidates = [];
const smokeResults = {};

function renderModelsBadge() {
  const scores = (snap && snap.scores) || [];
  const alertCnt = scores.filter(function (s) { return s.band === 'degraded' || s.flagship_leak_blocked; }).length;
  ['modelsAlertBadge', 'mobileModelsAlertBadge'].forEach(function (bid) {
    const el = document.getElementById(bid);
    if (el) {
      el.textContent = String(alertCnt);
      el.style.display = alertCnt > 0 ? 'inline-flex' : 'none';
    }
  });
}

function renderOnboarding(force) {
  const host = document.getElementById('onboardingSlot');
  if (!host) return;
  const st = (snap && snap.stats) || {};
  const bks = (snap && snap.backends) || [];
  const readyCnt = bks.filter(function (b) { return (b.status || (b.available ? 'ready' : 'missing')) === 'ready'; }).length;
  const show = Number(st.runs_total || 0) === 0 || readyCnt === 0;
  if (!_changed('onboard', { lang: lang, show: show, ready: readyCnt }) && !force) return;
  host.textContent = '';
  if (!show) {
    host.classList.add('tab-hidden');
    return;
  }
  host.classList.remove('tab-hidden');
  const card = _el('div', 'onboard-card');
  const head = _el('div', 'card-head');
  const titleWrap = _el('div');
  titleWrap.appendChild(_el('h2', '', t('onboard.title')));
  titleWrap.appendChild(_el('div', 'muted', t('onboard.sub')));
  head.appendChild(titleWrap);
  const acts = _el('div', 'controls');
  const b1 = _el('button', 'primary', t('onboard.scanBtn'));
  b1.type = 'button';
  b1.dataset.act = 'onboard-scan';
  const b2 = _el('button', '', t('onboard.hostBtn'));
  b2.type = 'button';
  b2.dataset.act = 'set-tab';
  b2.dataset.tab = 'system';
  acts.appendChild(b1);
  acts.appendChild(b2);
  head.appendChild(acts);
  card.appendChild(head);
  const steps = _el('div', 'onboard-steps');
  steps.appendChild(_el('div', 'onboard-step', t('onboard.step1')));
  steps.appendChild(_el('div', 'onboard-step', t('onboard.step2')));
  steps.appendChild(_el('div', 'onboard-step', t('onboard.step3')));
  card.appendChild(steps);
  host.appendChild(card);
}

function setBreakdownMode(mode) {
  curBreakdown = mode === 'repo' ? 'repo' : 'model';
  const mb = document.getElementById('bd-model-btn');
  const rb = document.getElementById('bd-repo-btn');
  if (mb) mb.classList.toggle('active', curBreakdown === 'model');
  if (rb) rb.classList.toggle('active', curBreakdown === 'repo');
  renderBreakdown(true);
}

function renderBreakdown(force) {
  const host = document.getElementById('breakdownBody');
  const cntEl = document.getElementById('breakdownCount');
  if (!host) return;
  const bd = (snap && snap.breakdowns) || {};
  const rows = curBreakdown === 'repo' ? (bd.by_repo || []) : (bd.by_model || []);
  if (!_changed('breakdown', { lang: lang, mode: curBreakdown, n: rows.length, top: rows.slice(0, 6) }) && !force) return;
  host.textContent = '';
  if (cntEl) cntEl.textContent = String(rows.length);
  if (!rows.length) {
    host.appendChild(_el('div', 'empty', t('breakdown.empty')));
    return;
  }
  const tbl = _el('table', 'mobile-cards');
  const thead = _el('thead');
  const htr = _el('tr');
  const cols = curBreakdown === 'repo'
    ? [t('breakdown.repo'), t('breakdown.runs'), t('breakdown.avgDur'), t('breakdown.shielded'), t('breakdown.cost')]
    : [t('breakdown.model'), t('breakdown.runs'), t('breakdown.avgDur'), t('breakdown.shielded'), t('breakdown.cost'), t('breakdown.cache')];
  cols.forEach(function (c) { htr.appendChild(_el('th', '', c)); });
  thead.appendChild(htr);
  tbl.appendChild(thead);
  const tbody = _el('tbody');
  rows.slice(0, 12).forEach(function (r) {
    const tr = _el('tr');
    const c1 = _el('td', 'mono trunc-cell', curBreakdown === 'repo' ? (r.repo || '-') : (r.key || '-'));
    c1.dataset.label = cols[0];
    tr.appendChild(c1);
    const c2 = _el('td', 'mono num nowrap', String(r.runs || 0) + ' (' + String(r.ok || 0) + '/' + String(r.failed || 0) + ')');
    c2.dataset.label = cols[1];
    tr.appendChild(c2);
    const c3 = _el('td', 'mono num nowrap', fmtMs(r.avg_duration_ms));
    c3.dataset.label = cols[2];
    tr.appendChild(c3);
    const c4 = _el('td', 'mono num nowrap', fmtTok(r.shielded_tokens));
    c4.dataset.label = cols[3];
    tr.appendChild(c4);
    const c5 = _el('td', 'mono num nowrap', fmtUsd(r.worker_cost_usd));
    c5.dataset.label = cols[4];
    tr.appendChild(c5);
    if (curBreakdown !== 'repo') {
      const c6 = _el('td', 'mono num nowrap', r.cache_hit_pct != null ? (Number(r.cache_hit_pct).toFixed(1) + '%') : '-');
      c6.dataset.label = cols[5];
      tr.appendChild(c6);
    }
    tbody.appendChild(tr);
  });
  tbl.appendChild(tbody);
  host.appendChild(tbl);
}

function _poolEntryId(entry) {
  if (typeof entry === 'string') return entry;
  if (entry && entry.group_id) return 'group:' + entry.group_id;
  if (entry && entry.backend && entry.model) return entry.backend + ':' + entry.model;
  return '';
}

function _allSelectableCandidates() {
  const base = Array.isArray(snap && snap.available_candidates) ? snap.available_candidates : [];
  const merged = [];
  const seen = {};
  base.concat(discoveredCandidates || []).forEach(function (c) {
    if (c && !seen[c]) { seen[c] = true; merged.push(c); }
  });
  return merged;
}

function _scoreSummaryForEntry(entry) {
  const scores = (snap && snap.scores) || [];
  if (!scores.length || !entry) return null;
  const b = String(entry.backend || '').toLowerCase();
  const m = String(entry.model || '').toLowerCase();
  const gid = entry.group_id ? String(entry.group_id).toLowerCase() : '';
  const sepIdx = m.indexOf(':');
  const mBase = sepIdx !== -1 ? m.slice(0, sepIdx) : m;
  const hits = scores.filter(function (s) {
    const tk = String(s.target_key || '').toLowerCase();
    if (gid && tk === ('group:' + b + '/' + gid)) return true;
    return tk.indexOf(':' + b + '/') !== -1 && (mBase && tk.indexOf(mBase) !== -1);
  });
  if (!hits.length) return null;
  hits.sort(function (a, b2) { return Number(a.score || 0) - Number(b2.score || 0); });
  return hits[0];
}

function renderModelsTab(force) {
  const editorHost = document.getElementById('rolePoolsEditor');
  const scHost = document.getElementById('scorecardBody');
  const rgHost = document.getElementById('routeGroupsBody');
  if (!editorHost || !scHost || !rgHost) return;

  const pools = (snap && snap.role_pool) || {};
  const scores = (snap && snap.scores) || [];
  const rgs = (snap && snap.route_groups) || [];
  const rPrefs = (snap && snap.routing_prefs) || {};
  const demotion = rPrefs.quality_demotion === 'auto_same_tier' ? 'auto_same_tier' : 'warn';
  const allCands = _allSelectableCandidates();

  document.querySelectorAll('#demotionSeg button[data-mode]').forEach(function (b) {
    b.classList.toggle('active', b.dataset.mode === demotion);
  });
  document.querySelectorAll('#scoreFilterChips button[data-sfilter]').forEach(function (b) {
    b.classList.toggle('active', b.dataset.sfilter === curScoreFilter);
  });

  const sig = {
    lang: lang,
    pools: pools,
    scores: scores,
    rgs: rgs,
    demotion: demotion,
    sf: curScoreFilter,
    cands: allCands,
    smoke: smokeResults
  };
  if (!_changed('models_tab', sig) && !force) return;

  // 1) Interactive Role Pools Editor
  editorHost.textContent = '';
  const roleDefs = [
    ['worker', 'backends.workerPool'],
    ['review_pool', 'backends.reviewPool'],
    ['fast', 'backends.fastPool']
  ];
  roleDefs.forEach(function (rd) {
    const roleKey = rd[0];
    const titleKey = rd[1];
    const items = Array.isArray(pools[roleKey]) ? pools[roleKey] : [];
    const currentIds = items.map(_poolEntryId).filter(Boolean);
    const card = _el('div', 'pool-editor');
    const head = _el('div', 'pool-card-head');
    head.appendChild(_el('span', 'pool-title', t(titleKey)));
    head.appendChild(_el('span', 'badge', String(items.length)));
    card.appendChild(head);

    if (!items.length) {
      card.appendChild(_el('div', 'muted', t('backends.poolEmpty')));
    } else {
      items.forEach(function (entry, idx) {
        const cid = _poolEntryId(entry);
        const row = _el('div', 'pool-row' + (idx === 0 ? ' primary' : ''));
        const main = _el('div', 'pool-row-main');
        const rankPill = _el('span', 'pill' + (idx === 0 ? ' band-trusted' : ''), idx === 0 ? t('models.primaryBadge') : t('models.backupBadge', { n: idx }));
        main.appendChild(rankPill);
        const labelTxt = entry.group_id
          ? ('group:' + entry.group_id + ' → ' + (entry.backend || '-') + '/' + (entry.model || '-'))
          : ((entry.backend || '-') + ':' + (entry.model || '-'));
        main.appendChild(_el('span', 'mono', labelTxt));
        if (entry.billing) main.appendChild(_el('span', 'pill', billingLabel(entry.billing)));
        const sc = _scoreSummaryForEntry(entry);
        if (sc) {
          const bCls = sc.band === 'degraded' ? 'band-degraded' : (sc.band === 'trusted' ? 'band-trusted' : 'band-standard');
          main.appendChild(_el('span', 'pill ' + bCls, Number(sc.score || 0).toFixed(0)));
        }
        const sm = smokeResults[cid];
        if (sm) {
          const smEl = _el('span', 'smoke-chip ' + (sm.ok ? 'ok' : 'err'), sm.ok ? t('models.smokeOk', { ms: fmtMs(sm.duration_ms) }) : t('models.smokeFail', { err: trunc(sm.error || 'err', 28) }));
          main.appendChild(smEl);
        }
        row.appendChild(main);

        const acts = _el('div', 'pool-row-acts');
        if (idx > 0) {
          const pBtn = _el('button', 'btn-sm', t('models.setPrimary'));
          pBtn.type = 'button';
          pBtn.dataset.act = 'pool-primary';
          pBtn.dataset.role = roleKey;
          pBtn.dataset.idx = String(idx);
          acts.appendChild(pBtn);

          const uBtn = _el('button', 'btn-sm', '▲');
          uBtn.type = 'button';
          uBtn.title = t('models.moveUp');
          uBtn.dataset.act = 'pool-move';
          uBtn.dataset.role = roleKey;
          uBtn.dataset.idx = String(idx);
          uBtn.dataset.delta = '-1';
          acts.appendChild(uBtn);
        }
        if (idx < items.length - 1) {
          const dBtn = _el('button', 'btn-sm', '▼');
          dBtn.type = 'button';
          dBtn.title = t('models.moveDown');
          dBtn.dataset.act = 'pool-move';
          dBtn.dataset.role = roleKey;
          dBtn.dataset.idx = String(idx);
          dBtn.dataset.delta = '1';
          acts.appendChild(dBtn);
        }
        const tBtn = _el('button', 'btn-sm', '⚡ ' + t('models.smokeBtn'));
        tBtn.type = 'button';
        tBtn.dataset.act = 'pool-smoke';
        tBtn.dataset.target = cid;
        acts.appendChild(tBtn);

        if (roleKey === 'review_pool' || items.length > 1) {
          const rmBtn = _el('button', 'btn-sm danger', '✕');
          rmBtn.type = 'button';
          rmBtn.title = t('models.removeBtn');
          rmBtn.dataset.act = 'pool-remove';
          rmBtn.dataset.role = roleKey;
          rmBtn.dataset.idx = String(idx);
          acts.appendChild(rmBtn);
        }
        row.appendChild(acts);
        card.appendChild(row);
      });
    }

    // Add candidate row
    const addChoices = allCands.filter(function (c) { return currentIds.indexOf(c) === -1; });
    const addRow = _el('div', 'pool-add-row');
    const sel = _el('select', 'pool-select');
    sel.id = 'pool-add-select-' + roleKey;
    const ph = _el('option', '', t('models.addPlaceholder'));
    ph.value = '';
    sel.appendChild(ph);
    addChoices.forEach(function (c) {
      const opt = _el('option', '', c);
      opt.value = c;
      sel.appendChild(opt);
    });
    const addBtn = _el('button', 'btn-sm', t('models.addBtn'));
    addBtn.type = 'button';
    addBtn.dataset.act = 'pool-add';
    addBtn.dataset.role = roleKey;
    if (!addChoices.length) addBtn.disabled = true;
    addRow.appendChild(sel);
    addRow.appendChild(addBtn);
    card.appendChild(addRow);
    editorHost.appendChild(card);
  });

  // 2) Empirical Model Scorecard
  scHost.textContent = '';
  const filteredScores = scores.filter(function (s) {
    if (curScoreFilter === 'degraded') return s.band === 'degraded';
    if (curScoreFilter === 'trusted') return s.band === 'trusted';
    if (curScoreFilter === 'blocked') return !!s.flagship_leak_blocked;
    return true;
  }).slice().sort(function (a, b) {
    const ab = a.flagship_leak_blocked ? 0 : (a.band === 'degraded' ? 1 : (a.band === 'standard' ? 2 : 3));
    const bb = b.flagship_leak_blocked ? 0 : (b.band === 'degraded' ? 1 : (b.band === 'standard' ? 2 : 3));
    if (ab !== bb) return ab - bb;
    return Number(a.score || 0) - Number(b.score || 0);
  });

  if (!filteredScores.length) {
    scHost.appendChild(_el('div', 'empty', t('models.noScores')));
  } else {
    const tbl = _el('table', 'mobile-cards');
    const thead = _el('thead');
    const htr = _el('tr');
    const hCols = [
      t('models.colTarget'), t('models.colScene'), t('models.colScore'),
      t('models.colBand'), t('models.colSamples'), t('models.colReliability'),
      t('models.colEwma'), t('models.colActions')
    ];
    hCols.forEach(function (c) { htr.appendChild(_el('th', '', c)); });
    thead.appendChild(htr);
    tbl.appendChild(thead);
    const tbody = _el('tbody');
    filteredScores.forEach(function (s) {
      const tr = _el('tr');
      const tdT = _el('td', 'mono');
      tdT.dataset.label = hCols[0];
      tdT.appendChild(_el('span', '', s.target_key || '-'));
      if (s.flagship_leak_blocked) {
        const blk = _el('span', 'pill band-degraded', t('models.leakBlocked'));
        blk.style.marginLeft = '6px';
        tdT.appendChild(blk);
      }
      tr.appendChild(tdT);

      const tdS = _el('td');
      tdS.dataset.label = hCols[1];
      tdS.appendChild(_el('span', 'pill', s.bucket || '-'));
      tr.appendChild(tdS);

      const scNum = clampPct(Number(s.score || 0));
      const tdVal = _el('td', 'mono num');
      tdVal.dataset.label = hCols[2];
      const sw = _el('div', 'score-bar-wrap');
      const track = _el('div', 'bar-track');
      const fill = _el('div', 'bar-fill ' + (s.band === 'degraded' ? 'err' : (s.band === 'trusted' ? 'ok' : 'accent')));
      fill.style.width = scNum + '%';
      track.appendChild(fill);
      sw.appendChild(track);
      sw.appendChild(_el('span', '', scNum.toFixed(1)));
      tdVal.appendChild(sw);
      tr.appendChild(tdVal);

      const tdB = _el('td');
      tdB.dataset.label = hCols[3];
      const bKey = 'models.band.' + (s.band || 'standard');
      const bCls = s.band === 'trusted' ? 'band-trusted' : (s.band === 'degraded' ? 'band-degraded' : 'band-standard');
      tdB.appendChild(_el('span', 'pill ' + bCls, t(bKey)));
      tr.appendChild(tdB);

      const tdN = _el('td', 'mono num nowrap', Number(s.n_eff || 0).toFixed(1) + ' (' + String(s.runs_total || 0) + ')');
      tdN.dataset.label = hCols[4];
      tr.appendChild(tdN);

      const tdR = _el('td', 'mono num nowrap', String(s.reworks || 0) + ' / ' + String(s.stalls || 0));
      tdR.dataset.label = hCols[5];
      tr.appendChild(tdR);

      const durTxt = s.ewma_duration_ms != null ? fmtMs(s.ewma_duration_ms) : '-';
      const costTxt = s.ewma_cost_usd != null ? fmtUsd(s.ewma_cost_usd) : '-';
      const tdE = _el('td', 'mono num nowrap', durTxt + ' · ' + costTxt);
      tdE.dataset.label = hCols[6];
      tr.appendChild(tdE);

      const tdA = _el('td');
      tdA.dataset.label = hCols[7];
      const actWrap = _el('div', 'pool-row-acts');
      if (s.flagship_leak_blocked) {
        const ub = _el('button', 'btn-sm', t('models.unblockBtn'));
        ub.type = 'button';
        ub.dataset.act = 'score-unblock';
        ub.dataset.targetKey = s.target_key || '';
        actWrap.appendChild(ub);
      }
      const rb = _el('button', 'btn-sm danger', t('models.resetBtn'));
      rb.type = 'button';
      rb.dataset.act = 'score-reset';
      rb.dataset.targetKey = s.target_key || '';
      actWrap.appendChild(rb);
      tdA.appendChild(actWrap);
      tr.appendChild(tdA);
      tbody.appendChild(tr);
    });
    tbl.appendChild(tbody);
    scHost.appendChild(tbl);
  }

  // 3) Route Groups
  rgHost.textContent = '';
  const rgCnt = document.getElementById('routeGroupsCount');
  if (rgCnt) rgCnt.textContent = String(rgs.length);
  if (!rgs.length) {
    rgHost.appendChild(_el('div', 'empty', t('models.noRouteGroups')));
  } else {
    const grid = _el('div', 'rg-grid');
    rgs.forEach(function (g) {
      const card = _el('div', 'rg-card');
      const head = _el('div', 'pool-card-head');
      head.appendChild(_el('span', 'mono pool-title', 'group:' + (g.group_id || '-')));
      head.appendChild(_el('span', 'pill', g.capability_band || 'read'));
      card.appendChild(head);
      card.appendChild(_el('div', 'mono muted', (g.backend || '-') + ' / ' + (g.model || '-')));
      const pills = _el('div', 'pill-group');
      if (g.billing) pills.appendChild(_el('span', 'pill', billingLabel(g.billing)));
      if (g.cache_sticky === true) pills.appendChild(_el('span', 'pill band-trusted', t('models.sticky')));
      if (g.resolved_model_observable === true) pills.appendChild(_el('span', 'pill band-trusted', t('models.observable')));
      else if (g.resolved_model_observable === false) pills.appendChild(_el('span', 'pill', t('models.opaque')));
      card.appendChild(pills);
      grid.appendChild(card);
    });
    rgHost.appendChild(grid);
  }
}

function setPluginsSub(sub) {
  curPluginsSub = sub === 'scenes' ? 'scenes' : 'plugins';
  const pb = document.getElementById('sub-plugins-btn');
  const sb = document.getElementById('sub-scenes-btn');
  const pw = document.getElementById('pluginsWrap');
  const hc = document.getElementById('pluginsHeadControls');
  const sc = document.getElementById('scenesBody');
  if (pb) pb.classList.toggle('active', curPluginsSub === 'plugins');
  if (sb) sb.classList.toggle('active', curPluginsSub === 'scenes');
  if (pw) pw.classList.toggle('tab-hidden', curPluginsSub !== 'plugins');
  if (hc) hc.classList.toggle('tab-hidden', curPluginsSub !== 'plugins');
  if (sc) sc.classList.toggle('tab-hidden', curPluginsSub !== 'scenes');
  renderScenesCatalog(true);
}

function renderScenesCatalog(force) {
  const host = document.getElementById('scenesBody');
  const cntEl = document.getElementById('scenesSubCount');
  if (!host) return;
  const list = Array.isArray(snap && snap.scenes) ? snap.scenes : [];
  if (cntEl) cntEl.textContent = '(' + list.length + ')';
  if (!_changed('scenes_cat', { lang: lang, sub: curPluginsSub, n: list.length }) && !force) return;
  host.textContent = '';
  if (!list.length) {
    host.appendChild(_el('div', 'empty', t('scenes.empty')));
    return;
  }
  const tbl = _el('table', 'mobile-cards');
  const thead = _el('thead');
  const htr = _el('tr');
  const cols = [t('scenes.colName'), t('scenes.colPool'), t('scenes.colAccess'), t('scenes.colTrust'), t('scenes.colRounds'), t('scenes.colSource'), t('scenes.colDesc')];
  cols.forEach(function (c) { htr.appendChild(_el('th', '', c)); });
  thead.appendChild(htr);
  tbl.appendChild(thead);
  const tbody = _el('tbody');
  list.forEach(function (sc) {
    const tr = _el('tr');
    const sname = sc.name || '-';
    const poolName = sname === 'fast' ? 'fast' : ((sname === 'review-diff' || sname === 'check-plan' || sname === 'independent-plan') ? 'review_pool' : 'worker');
    const td1 = _el('td', 'mono'); td1.dataset.label = cols[0]; td1.appendChild(_el('span', 'pill', sname)); tr.appendChild(td1);
    const td2 = _el('td', 'mono', poolName); td2.dataset.label = cols[1]; tr.appendChild(td2);
    const td3 = _el('td'); td3.dataset.label = cols[2]; td3.appendChild(_el('span', 'pill', sc.access || 'read')); tr.appendChild(td3);
    const td4 = _el('td'); td4.dataset.label = cols[3]; td4.appendChild(_el('span', 'pill', sc.trust || 'read')); tr.appendChild(td4);
    const td5 = _el('td', 'mono num', sc.max_rounds ? String(sc.max_rounds) : '-'); td5.dataset.label = cols[4]; tr.appendChild(td5);
    const td6 = _el('td', 'mono muted', sc.source || 'builtin'); td6.dataset.label = cols[5]; tr.appendChild(td6);
    const td7 = _el('td', '', sc.description || '-'); td7.dataset.label = cols[6]; tr.appendChild(td7);
    tbody.appendChild(tr);
  });
  tbl.appendChild(tbody);
  host.appendChild(tbl);
}

async function submitFeedback(runId, dir, targetKey, scene, isGray, btnEl) {
  if (!runId || !dir) return;
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api('/api/feedback', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ run_id: runId, direction: dir, target_key: targetKey || undefined, scene: scene || undefined, gray: !!isGray })
    });
    if (res && res.ok) {
      const deltaStr = (Number(res.score_delta || 0) >= 0 ? '+' : '') + Number(res.score_delta || 0).toFixed(1);
      showToast(t(dir === 'up' ? 'feedback.savedUp' : 'feedback.savedDown', { score: Number(res.score || 0).toFixed(1), delta: deltaStr }), 'ok');
      _clearSigs();
      await refresh(false);
      if (drawerState && drawerState.kind === 'event') renderDrawer();
    } else if (res && res.reason === 'already_recorded') {
      showToast(t('feedback.already'), 'ok');
    } else if (res && res.reason === 'local_learning_disabled') {
      showToast(t('feedback.disabled'), 'err');
    } else {
      showToast((res && (res.error || res.reason)) || 'Error', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

async function updatePoolCandidates(role, nextIds, btnEl) {
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api('/api/pools/update', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role: role, candidates: nextIds })
    });
    if (res && res.ok) {
      showToast(t('models.poolSaved', { role: role }), 'ok');
      _clearSigs();
      await refresh(false);
    } else {
      showToast((res && res.error) || 'Failed to update pool', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

async function runSmokeProbeUi(target, btnEl) {
  if (!target) return;
  const orig = btnEl ? btnEl.textContent : '';
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = t('models.testing'); }
  try {
    const res = await api('/api/pools/smoke', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target: target })
    });
    smokeResults[target] = res || { ok: false, error: 'no_response' };
    showToast(res && res.ok ? t('models.smokeOk', { ms: fmtMs(res.duration_ms) }) : t('models.smokeFail', { err: (res && res.error) || 'error' }), res && res.ok ? 'ok' : 'err');
    renderModelsTab(true);
  } catch (err) {
    smokeResults[target] = { ok: false, error: String(err) };
    showToast(String(err), 'err');
    renderModelsTab(true);
  } finally {
    if (btnEl) { btnEl.disabled = false; btnEl.textContent = orig; }
  }
}

async function scanInstalledModelsUi(btnEl) {
  const orig = btnEl ? btnEl.textContent : '';
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = t('models.scanning'); }
  try {
    const res = await api('/api/pools/discover', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}'
    });
    if (res && res.ok) {
      discoveredCandidates = Array.isArray(res.candidates) ? res.candidates : [];
      showToast(t('models.scanDone', { count: discoveredCandidates.length }), 'ok');
      renderModelsTab(true);
    } else {
      showToast((res && res.error) || 'Scan failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) { btnEl.disabled = false; btnEl.textContent = orig; }
  }
}

async function saveDemotionPrefUi(mode, btnEl) {
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api('/api/routing/prefs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ quality_demotion: mode })
    });
    if (res && res.ok) {
      showToast(t('models.demotionSaved', { mode: mode }), 'ok');
      _clearSigs();
      await refresh(false);
    } else {
      showToast((res && res.error) || 'Failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

async function resetScoreUi(targetKey, allFlag, btnEl) {
  if (!btnEl) return;
  if (btnEl.dataset.armed !== '1') {
    btnEl.dataset.armed = '1';
    btnEl.dataset.origLabel = btnEl.textContent;
    btnEl.textContent = allFlag ? t('models.resetAllConfirm') : t('models.resetConfirm');
    setTimeout(function () {
      if (btnEl.dataset.armed === '1') {
        btnEl.dataset.armed = '0';
        btnEl.textContent = btnEl.dataset.origLabel || t('models.resetBtn');
      }
    }, 3500);
    return;
  }
  btnEl.dataset.armed = '0';
  btnEl.disabled = true;
  try {
    const res = await api('/api/scores/reset', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(allFlag ? { all: true } : { target_key: targetKey })
    });
    if (res && res.ok) {
      showToast(allFlag ? t('models.resetAllDone') : t('models.resetDone', { target: targetKey }), 'ok');
      _clearSigs();
      await refresh(false);
    } else {
      showToast((res && res.error) || 'Reset failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    btnEl.disabled = false;
    btnEl.textContent = btnEl.dataset.origLabel || (allFlag ? t('models.resetAllScores') : t('models.resetBtn'));
  }
}

async function unblockScoreUi(targetKey, btnEl) {
  if (!targetKey) return;
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await api('/api/scores/unblock', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target_key: targetKey })
    });
    if (res && res.ok) {
      showToast(t('models.unblockDone', { target: targetKey }), 'ok');
      _clearSigs();
      await refresh(false);
    } else {
      showToast((res && res.error) || 'Unblock failed', 'err');
    }
  } catch (err) {
    showToast(String(err), 'err');
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

function _formatPoolCard(titleKey, items) {
  const list = Array.isArray(items) ? items : [];
  let inner = '';
  if (!list.length) {
    inner = '<span class="muted">' + esc(t('backends.poolEmpty')) + '</span>';
  } else {
    inner = '<div class="pill-group">' + list.map(function (entry) {
      if (typeof entry === 'string') return '<span class="pill">' + esc(entry) + '</span>';
      const label = entry.group_id
        ? ('group:' + entry.group_id + ' → ' + (entry.backend || '-') + '/' + (entry.model || '-'))
        : ((entry.backend || '-') + '/' + (entry.model || '-'));
      const band = entry.capability_band ? (' · ' + entry.capability_band) : '';
      return '<span class="pill">' + esc(label + band) + '</span>';
    }).join('') + '</div>';
  }
  return '<div class="pool-card"><div class="pool-card-head"><span class="pool-title">' + esc(t(titleKey)) + '</span><span class="badge">' + list.length + '</span></div>' + inner + '</div>';
}

function renderBackends(force) {
  const list = (snap && snap.backends) || [];
  const pools = (snap && snap.role_pool) || {};
  if (!_changed('backends', { lang: lang, list: list, pools: pools }) && !force) return;
  const sorted = list.slice().sort(function (a, b) {
    const sa = (a.status || (a.available ? 'ready' : 'missing')) === 'ready' ? 0 : 1;
    const sb = (b.status || (b.available ? 'ready' : 'missing')) === 'ready' ? 0 : 1;
    return sa - sb;
  });
  const rows = sorted.map(function (b) {
    const st = b.status || (b.available ? 'ready' : 'missing');
    const rowCls = st === 'ready' ? '' : ' class="row-dim"';
    const billPill = (b.billing && b.billing !== 'api') ? ('<span class="pill">' + esc(billingLabel(b.billing)) + '</span>') : '';
    return '<tr' + rowCls + '><td><div class="pill-group"><span class="mono">' + esc(b.name) + '</span>' + billPill + '</div></td>' +
      '<td><span class="pill st-' + esc(st) + '">' + esc(statusLabel(st)) + '</span></td>' +
      '<td class="mono nowrap">' + esc(b.default_worker_model || '-') + '</td>' +
      '<td class="muted">' + renderInlineCodeHtml(b.cold_start_note || '') + '</td></tr>';
  }).join('');
  const poolCards = '<h3 style="margin-top:16px;">' + esc(t('backends.poolsHeading')) + '</h3><div class="pool-grid">' +
    _formatPoolCard('backends.workerPool', pools.worker) +
    _formatPoolCard('backends.reviewPool', pools.review_pool) +
    _formatPoolCard('backends.fastPool', pools.fast) +
    '</div><details class="raw-details"><summary>' + esc(t('backends.rawPools')) + '</summary><pre class="mono">' + esc(JSON.stringify(pools, null, 2)) + '</pre></details>';
  document.getElementById('backendsBody').innerHTML = '<div class="table-scroll"><table><thead><tr><th>' + esc(t('backends.backend')) + '</th><th>' + esc(t('backends.status')) + '</th><th>' + esc(t('backends.boundWorker')) + '</th><th>' + esc(t('backends.notes')) + '</th></tr></thead><tbody>' + rows + '</tbody></table></div>' + poolCards;
}

function renderGuardrails(force) {
  const g = (snap && snap.guardrails) || {};
  const sn = (snap && snap.snippets) || {};
  if (!_changed('guardrails', { lang: lang, g: g, snip: activeSnipKey }) && !force) return;
  clearArmedReset();
  const breakerEntries = Object.keys((g.breaker && g.breaker.entries) || {}).length;
  const roundsEntries = Object.keys(g.rounds || {}).length;
  document.getElementById('guardrailsBody').innerHTML =
    '<div class="summary-list">' +
    '<span>' + esc(t('guard.breakerSummary')) + ': <strong class="mono num">' + breakerEntries + '</strong></span>' +
    '<span>' + esc(t('guard.roundsSummary')) + ': <strong class="mono num">' + roundsEntries + '</strong></span>' +
    '</div>' +
    '<div class="muted mono" style="font-size:11px;overflow-wrap:anywhere;">' + esc(t('guard.stateDir')) + ': ' + esc(g.state_dir || '-') + '</div>' +
    '<details class="raw-details"><summary>' + esc(t('guard.rawState')) + '</summary><pre class="mono">breaker.json: ' + esc(JSON.stringify(g.breaker || {}, null, 2)) + '\n\nrounds.json: ' + esc(JSON.stringify(g.rounds || {}, null, 2)) + '</pre></details>';

  const snipKeys = [
    ['antigravity', 'guard.antigravity'],
    ['claude_code', 'guard.claudeCode'],
    ['codex', 'guard.codex'],
    ['claude_code_hook', 'guard.claudeHook'],
    ['cursor', 'guard.cursor'],
    ['cursor_hook', 'guard.cursorHook']
  ];
  const activePair = snipKeys.find(function (p) { return p[0] === activeSnipKey; }) || snipKeys[0];
  const chips = snipKeys.map(function (pair) {
    const on = activeSnipKey === pair[0];
    return '<button type="button" class="chip-btn' + (on ? ' active' : '') + '" aria-pressed="' + (on ? 'true' : 'false') + '" data-act="show-snip" data-snip="' + pair[0] + '">' + esc(t(pair[1])) + '</button>';
  }).join('');
  const snipText = sn[activeSnipKey] || sn.antigravity || '';
  document.getElementById('snippetsBody').innerHTML =
    '<div class="chip-bar" style="margin-bottom:8px;">' + chips + '</div>' +
    '<div class="code-box"><div class="code-box-head"><span class="mono">' + esc(t(activePair[1])) + '</span>' +
    '<button type="button" class="btn-sm" id="snipCopyBtn" data-act="copy-text" data-copy-text="' + esc(snipText) + '" data-orig-label="' + esc(t('plugins.copy')) + '">' + esc(t('plugins.copy')) + '</button>' +
    '</div><pre id="snipCode" class="mono">' + esc(snipText) + '</pre></div>';
}
function showSnip(k) {
  activeSnipKey = k || 'antigravity';
  renderGuardrails(true);
}

function clearArmedReset() {
  armedResetTarget = '';
  if (armedResetTimer) { clearTimeout(armedResetTimer); armedResetTimer = null; }
  document.querySelectorAll('button[data-act="reset-guardrail"]').forEach(function (b) {
    b.classList.remove('armed');
    if (b.dataset.i18n) b.textContent = t(b.dataset.i18n);
  });
}

async function resetGuardrail(target, btn) {
  if (armedResetTarget !== target) {
    clearArmedReset();
    armedResetTarget = target;
    if (btn) {
      btn.classList.add('armed');
      btn.textContent = t('guard.confirmAgain');
    }
    armedResetTimer = setTimeout(clearArmedReset, 4000);
    return;
  }
  clearArmedReset();
  if (btn) btn.disabled = true;
  try {
    const res = await api('/api/reset/' + encodeURIComponent(target), { method: 'POST' });
    if (!res || res.error) { showToast(t('toast.actionFailed'), 'err'); }
    else { showToast(t('toast.resetDone'), 'ok'); }
    _clearSigs();
    await refresh(false);
  } catch (err) {
    showToast(t('toast.actionFailed'), 'err');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function onFilterChange() {
  state.repo = document.getElementById('fRepo').value;
  state.scene = document.getElementById('fScene').value;
  state.backend = document.getElementById('fBackend').value;
  state.outcome = document.getElementById('fOutcome').value;
  pages.events = 1;
  pages.chains = 1;
  populateFilters(true);
  syncUrl();
  renderActivityView(true);
}
function onSearch() {
  state.q = document.getElementById('filter-search').value;
  pages.events = 1;
  pages.chains = 1;
  syncUrl();
  renderActivityView(true);
}
function resetFilters() {
  closeAllMenus();
  state.repo = ''; state.scene = ''; state.backend = ''; state.outcome = ''; state.q = '';
  pages.events = 1; pages.chains = 1;
  const s = document.getElementById('filter-search');
  if (s) s.value = '';
  populateFilters(true);
  syncUrl();
  renderActivityView(true);
}
function syncUrl() {
  const p = new URLSearchParams();
  p.append('window', curWin);
  if (curTab !== 'overview') p.append('tab', curTab);
  if (curTab === 'activity' && timelineMode !== 'events') p.append('view', timelineMode);
  if (state.repo) p.append('repo', state.repo);
  if (state.scene) p.append('scene', state.scene);
  if (state.backend) p.append('backend', state.backend);
  if (state.outcome) p.append('outcome', state.outcome);
  if (state.q) p.append('q', state.q);
  if (pages.events > 1) p.append('events_page', String(pages.events));
  if (pages.chains > 1) p.append('chains_page', String(pages.chains));
  if (pages.jobs > 1) p.append('jobs_page', String(pages.jobs));
  if (pages.plugins > 1) p.append('plugins_page', String(pages.plugins));
  const qs = p.toString();
  try { history.replaceState(null, '', qs ? ('?' + qs) : location.pathname); } catch (e) {}
}
function restoreFromUrl() {
  const p = new URLSearchParams(location.search);
  const w = p.getAll('window')[0];
  curWin = (w === 'today' || w === '7d' || w === 'all') ? w : 'all';
  const tb = p.getAll('tab')[0];
  curTab = (tb === 'models' || tb === 'activity' || tb === 'plugins' || tb === 'system') ? tb : 'overview';
  const vw = p.getAll('view')[0];
  timelineMode = (vw === 'chains' || vw === 'jobs') ? vw : 'events';
  state.repo = p.getAll('repo')[0] || '';
  state.scene = p.getAll('scene')[0] || '';
  state.backend = p.getAll('backend')[0] || '';
  state.outcome = p.getAll('outcome')[0] || '';
  state.q = p.getAll('q')[0] || '';
  pages.events = Math.max(1, parseInt(p.getAll('events_page')[0] || '1', 10) || 1);
  pages.chains = Math.max(1, parseInt(p.getAll('chains_page')[0] || '1', 10) || 1);
  pages.jobs = Math.max(1, parseInt(p.getAll('jobs_page')[0] || '1', 10) || 1);
  pages.plugins = Math.max(1, parseInt(p.getAll('plugins_page')[0] || '1', 10) || 1);
  const s = document.getElementById('filter-search');
  if (s) s.value = state.q;
  document.querySelectorAll('button[data-win]').forEach(function (b) {
    b.classList.toggle('active', b.dataset.win === curWin);
  });
  setMainTab(curTab, true);
  setTimelineMode(timelineMode, true);
}

// Tooltip hover & keyboard focus handlers
document.addEventListener('pointerover', function (ev) {
  const btn = ev.target && ev.target.closest ? ev.target.closest(".tip-btn[data-tip-key]") : null;
  if (btn) showTooltip(btn, btn.dataset.tipKey);
});
document.addEventListener('pointerout', function (ev) {
  const btn = ev.target && ev.target.closest ? ev.target.closest(".tip-btn[data-tip-key]") : null;
  if (btn) hideTooltip();
});
document.addEventListener('focusin', function (ev) {
  const btn = ev.target && ev.target.closest ? ev.target.closest(".tip-btn[data-tip-key]") : null;
  if (btn) showTooltip(btn, btn.dataset.tipKey);
});
document.addEventListener('focusout', function (ev) {
  const btn = ev.target && ev.target.closest ? ev.target.closest(".tip-btn[data-tip-key]") : null;
  if (btn) hideTooltip();
});

// Delegated click listeners (zero inline on*= attributes; compatible with strict nonce CSP)
document.addEventListener('click', function (ev) {
  const inSelect = ev.target && ev.target.closest ? ev.target.closest(".ao-select") : null;
  if (!inSelect) closeAllMenus();

  const tEl = ev.target && ev.target.closest ? ev.target.closest("[data-act]") : null;
  if (!tEl) return;
  const act = tEl.dataset.act;
  if (act === 'toggle-menu') {
    const mid = tEl.dataset.menuId || '';
    const wasOpen = openMenuId === mid;
    closeAllMenus();
    if (!wasOpen && mid) {
      openMenuId = mid;
      const box = tEl.closest(".ao-select");
      if (box) {
        box.classList.add('open');
        tEl.setAttribute('aria-expanded', 'true');
      }
    }
    return;
  }
  if (act === 'select-filter') {
    const mid = tEl.dataset.menuId || '';
    const val = tEl.dataset.val != null ? tEl.dataset.val : '';
    const sel = document.getElementById(mid);
    if (sel) sel.value = val;
    closeAllMenus();
    onFilterChange();
    return;
  }
  if (act === 'select-trace') {
    const val = tEl.dataset.val || '';
    closeAllMenus();
    if (val) openTrace(val);
    return;
  }
  if (act === 'close-drawer') { closeDrawer(); return; }
  if (act === 'set-tab') { setMainTab(tEl.dataset.tab); return; }
  if (act === 'set-win') { setWin(tEl.dataset.win); return; }
  if (act === 'refresh') { _clearSigs(); refresh(false); return; }
  if (act === 'toggle-theme') { toggleTheme(); return; }
  if (act === 'toggle-lang') { toggleLang(); return; }
  if (act === 'set-timeline') { setTimelineMode(tEl.dataset.mode); return; }
  if (act === 'goto-activity') { setMainTab('activity'); setTimelineMode('events'); return; }
  if (act === 'goto-jobs') { setMainTab('activity'); setTimelineMode('jobs'); return; }
  if (act === 'filter-scene') {
    state.scene = tEl.dataset.scene || '';
    pages.events = 1;
    setMainTab('activity');
    setTimelineMode('events');
    populateFilters(true);
    renderEvents(true);
    syncUrl();
    return;
  }
  if (act === 'view-guardrails') {
    state.outcome = '__guardrail__';
    pages.events = 1;
    setMainTab('activity');
    setTimelineMode('events');
    populateFilters(true);
    renderEvents(true);
    syncUrl();
    return;
  }
  if (act === 'set-job-filter') {
    state.jobFilter = tEl.dataset.jfilter || 'all';
    pages.jobs = 1;
    document.querySelectorAll('button[data-act="set-job-filter"]').forEach(function (b) {
      b.classList.toggle('active', b.dataset.jfilter === state.jobFilter);
    });
    syncUrl();
    renderJobs(true);
    return;
  }
  if (act === 'set-plugin-kind') {
    state.pluginsKind = tEl.dataset.kind || '';
    pages.plugins = 1;
    syncUrl();
    renderPlugins(true);
    return;
  }
  if (act === 'pick-preset') {
    requestPluginPreset(tEl.dataset.preset || '');
    return;
  }
  if (act === 'page-step') {
    const tgt = tEl.dataset.target;
    const nextP = Math.max(1, parseInt(tEl.dataset.page || '1', 10) || 1);
    if (tgt && pages[tgt] != null) {
      pages[tgt] = nextP;
      syncUrl();
      if (tgt === 'plugins') renderPlugins(true);
      else renderActivityView(true);
    }
    return;
  }
  if (act === 'reset-filters') { resetFilters(); return; }
  if (act === 'reset-guardrail') { resetGuardrail(tEl.dataset.target, tEl); return; }
  if (act === 'toggle-ui-autostart') { saveUiPrefs({ auto_start: tEl.dataset.nextEnabled === '1' }, tEl); return; }
  if (act === 'set-ui-idle') { saveUiPrefs({ idle_shutdown_min: parseInt(tEl.dataset.idleMin || '0', 10) || 0 }, tEl); return; }
  if (act === 'stop-ui-service') { stopUiService(tEl); return; }
  if (act === 'set-update-mode') { saveUpdatePrefs({ mode: tEl.dataset.mode }, tEl); return; }
  if (act === 'toggle-plugins-auto') { saveUpdatePrefs({ plugins_auto_update: tEl.dataset.nextEnabled === '1' }, tEl); return; }
  if (act === 'cancel-job') { ev.stopPropagation(); cancelJob(tEl.dataset.jobId, tEl); return; }
  if (act === 'open-job') { ev.stopPropagation(); openJobDetail(tEl.dataset.jobId); return; }
  if (act === 'open-chain') { openChainRow(tEl); return; }
  if (act === 'open-event') { openEventRow(tEl); return; }
  if (act === 'open-recent') { openRecentRow(tEl); return; }
  if (act === 'open-trace') { openTrace(tEl.dataset.trace); return; }
  if (act === 'show-snip') { showSnip(tEl.dataset.snip); return; }
  if (act === 'toggle-plugin') { togglePluginState(tEl.dataset.pluginId, tEl.dataset.nextEnabled === '1', tEl); return; }
  if (act === 'confirm-preset') { confirmPluginPreset(tEl); return; }
  if (act === 'cancel-preset') { cancelPluginPreset(); return; }
  if (act === 'open-plugin') { openPluginDetail(tEl.dataset.pluginId); return; }
  if (act === 'open-cli-guide') { openCliGuide(); return; }
  if (act === 'set-breakdown') { setBreakdownMode(tEl.dataset.mode); return; }
  if (act === 'set-plugins-sub') { setPluginsSub(tEl.dataset.sub); return; }
  if (act === 'set-score-filter') { curScoreFilter = tEl.dataset.sfilter || 'all'; renderModelsTab(true); return; }
  if (act === 'set-demotion') { saveDemotionPrefUi(tEl.dataset.mode, tEl); return; }
  if (act === 'scan-models') { scanInstalledModelsUi(tEl); return; }
  if (act === 'onboard-scan') { setMainTab('models'); scanInstalledModelsUi(document.getElementById('scanModelsBtn')); return; }
  if (act === 'vote-feedback') {
    submitFeedback(tEl.dataset.runId, tEl.dataset.dir, tEl.dataset.targetKey, tEl.dataset.scene, tEl.dataset.gray === '1', tEl);
    return;
  }
  if (act === 'pool-smoke') { runSmokeProbeUi(tEl.dataset.target, tEl); return; }
  if (act === 'pool-primary' || act === 'pool-move' || act === 'pool-remove' || act === 'pool-add') {
    const role = tEl.dataset.role || '';
    const list = (((snap && snap.role_pool) || {})[role] || []).map(_poolEntryId).filter(Boolean);
    const idx = parseInt(tEl.dataset.idx || '-1', 10);
    if (act === 'pool-primary' && idx > 0 && idx < list.length) {
      const picked = list.splice(idx, 1)[0];
      list.unshift(picked);
      updatePoolCandidates(role, list, tEl);
    } else if (act === 'pool-move' && idx >= 0 && idx < list.length) {
      const d = parseInt(tEl.dataset.delta || '0', 10);
      const ni = idx + d;
      if (ni >= 0 && ni < list.length) {
        const tmp = list[idx]; list[idx] = list[ni]; list[ni] = tmp;
        updatePoolCandidates(role, list, tEl);
      }
    } else if (act === 'pool-remove' && idx >= 0 && idx < list.length) {
      list.splice(idx, 1);
      updatePoolCandidates(role, list, tEl);
    } else if (act === 'pool-add') {
      const sel = document.getElementById('pool-add-select-' + role);
      const val = sel ? String(sel.value || '').trim() : '';
      if (val && list.indexOf(val) === -1) {
        list.push(val);
        updatePoolCandidates(role, list, tEl);
      }
    }
    return;
  }
  if (act === 'score-reset') { resetScoreUi(tEl.dataset.targetKey, false, tEl); return; }
  if (act === 'reset-all-scores') { resetScoreUi('', true, tEl); return; }
  if (act === 'score-unblock') { unblockScoreUi(tEl.dataset.targetKey, tEl); return; }
  if (act === 'pick-pause-choice') {
    let card = tEl;
    while (card && !(card.classList && card.classList.contains('pause-card'))) {
      card = card.parentElement;
    }
    if (card) {
      const jid = tEl.dataset.jobId || card.dataset.jobId || '';
      const choice = tEl.dataset.choice || '';
      const cmd = 'python3 scripts/offload.py resume ' + jid + ' --input ' + _shellQuoteArg(choice);
      card.querySelectorAll('.choice-chip').forEach(function (c) { c.classList.toggle('active', c === tEl); });
      const codeEl = card.querySelector('.pause-cmd');
      if (codeEl) codeEl.textContent = cmd;
      const copyBtn = card.querySelector('[data-act="copy-text"]');
      if (copyBtn) copyBtn.dataset.copyText = cmd;
    }
    return;
  }
  if (act === 'copy-text') {
    const txt = tEl.dataset.copyText || '';
    const orig = tEl.dataset.origLabel || tEl.textContent || t('plugins.copy');
    tEl.dataset.origLabel = orig;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).then(function () {
        tEl.textContent = t('plugins.copied');
        showToast(t('toast.copied'), 'ok');
        setTimeout(function () { tEl.textContent = tEl.dataset.origLabel || orig; }, 1400);
      }).catch(function () {
        showToast(t('toast.copyFailed'), 'err');
      });
    } else {
      showToast(t('toast.copyFailed'), 'err');
    }
    return;
  }
});

document.addEventListener('change', function (ev) {
  const id = ev.target && ev.target.id;
  if (id === 'fRepo' || id === 'fScene' || id === 'fBackend' || id === 'fOutcome') { onFilterChange(); return; }
  if (id === 'trace-picker') { onTracePick(ev.target.value); return; }
  if (id === 'pluginPreset') { requestPluginPreset(ev.target.value); return; }
});

document.addEventListener('input', function (ev) {
  const id = ev.target && ev.target.id;
  if (id === 'filter-search') { onSearch(); return; }
  if (id === 'jobs-search') { state.jobsQ = ev.target.value || ''; pages.jobs = 1; syncUrl(); renderJobs(true); return; }
  if (id === 'plugins-search') { state.pluginsQ = ev.target.value || ''; pages.plugins = 1; syncUrl(); renderPlugins(true); return; }
});

document.addEventListener('keydown', function (ev) {
  if (openMenuId && (ev.key === 'ArrowDown' || ev.key === 'ArrowUp')) {
    const box = document.querySelector('.ao-select.open');
    if (box) {
      const opts = Array.from(box.querySelectorAll('.ao-opt'));
      if (opts.length) {
        ev.preventDefault();
        const cur = opts.indexOf(document.activeElement);
        const dir = ev.key === 'ArrowDown' ? 1 : -1;
        const nextIdx = cur < 0 ? 0 : (cur + dir + opts.length) % opts.length;
        opts[nextIdx].focus();
        return;
      }
    }
  }
  const dr = document.getElementById('detail-drawer');
  if (ev.key === 'Tab' && dr && dr.classList.contains('open')) {
    const focusables = Array.from(dr.querySelectorAll('button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])')).filter(function (n) { return n.offsetParent !== null; });
    if (focusables.length) {
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); return; }
      if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); return; }
      if (!dr.contains(document.activeElement)) { ev.preventDefault(); first.focus(); return; }
    }
  }
  const el = ev.target || {};
  const tag = String(el.tagName || '').toLowerCase();
  const typing = tag === 'input' || tag === 'textarea' || tag === 'select' || el.isContentEditable === true;
  if (ev.key === 'Escape') {
    if (openMenuId) { closeAllMenus(true); return; }
    hideTooltip();
    closeDrawer();
    clearArmedReset();
    clearArmedStopUi();
    cancelPluginPreset();
    return;
  }
  if ((ev.key === 'Enter' || ev.key === ' ') && !typing && el.matches && el.matches('tr.row-click[data-act]')) {
    ev.preventDefault();
    el.click();
    return;
  }
  if (ev.key === '/' && !typing) {
    ev.preventDefault();
    if (curTab === 'plugins') {
      const ps = document.getElementById('plugins-search');
      if (ps) ps.focus();
      return;
    }
    if (curTab !== 'activity') setMainTab('activity');
    if (timelineMode === 'jobs') {
      const js = document.getElementById('jobs-search');
      if (js) js.focus();
    } else {
      const s = document.getElementById('filter-search');
      if (s) s.focus();
    }
  }
});

lang = readLs('ao_lang') || (((navigator.language || '').toLowerCase().indexOf('zh') === 0) ? 'zh' : 'en');
if (lang !== 'zh' && lang !== 'en') lang = 'en';
applyTheme(readLs('ao_theme') || 'dark');
restoreFromUrl();
applyI18n();
refresh(false);
setInterval(function () {
  const box = document.getElementById('autoPoll');
  if (box && box.checked) refresh(true);
}, 3000);
</script>
</body>
</html>
"""

def render_dashboard_html(csrf_token: str, *, csp_nonce: str | None = None) -> str:
    """Return the self-contained single-file HTML/CSS/JS dashboard with nonce CSP."""
    nonce = csp_nonce or secrets.token_urlsafe(16)
    i18n_json = json.dumps(I18N, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    page = _DASHBOARD_TEMPLATE
    page = page.replace("__CSP_NONCE__", nonce)
    page = page.replace("__CSRF_JSON__", json.dumps(str(csrf_token)))
    page = page.replace("__I18N_JSON__", i18n_json)
    return page


def build_csp_header(nonce: str) -> str:
    return (
        f"default-src 'self'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; "
        "connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    )


def create_dashboard_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    state_dir: pathlib.Path | None = None,
    log_dir: pathlib.Path | None = None,
    config_dir: pathlib.Path | None = None,
    cwd: str | None = None,
    csrf_token: str | None = None,
) -> tuple[http.server.ThreadingHTTPServer, str]:
    """Create a loopback-only local HTTP dashboard server (does not start serving yet)."""
    if host not in ALLOWED_LOOPBACK_HOSTS:
        raise ValueError(f"Dashboard host must be loopback ({sorted(ALLOWED_LOOPBACK_HOSTS)}), got {host!r}")
    token = csrf_token or secrets.token_hex(16)
    token_bytes = token.encode("utf-8")
    st_root = _derive_state_root(state_dir)
    last_activity = [time.monotonic()]
    cfg_path_override = (config_dir / "config.json") if config_dir is not None else None

    class DashboardHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_forbidden_html(self, message: str) -> None:
            body = (
                "<!doctype html><html><head><meta charset='utf-8'><title>403 Forbidden</title></head>"
                f"<body><h1>403 Forbidden</h1><p>{html.escape(message)}</p></body></html>"
            ).encode("utf-8")
            self.send_response(403)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self, max_bytes: int = 65536) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length")
            if raw_len is None or not raw_len.strip():
                raise ValueError("missing_content_length")
            try:
                length = int(raw_len.strip())
            except ValueError:
                raise ValueError("invalid_content_length")
            if length <= 0 or length > max_bytes:
                raise ValueError("invalid_body_size")
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("json_object_required")
            return data

        def _bound_port(self) -> int:
            return int(self.server.server_address[1])

        def _validate_host(self) -> bool:
            host_headers = self.headers.get_all("Host") or []
            if len(host_headers) != 1:
                self._send_json(403, {"ok": False, "error": "invalid_host"})
                return False
            raw_host = host_headers[0].strip().lower()
            bound_port = self._bound_port()
            allowed_hosts = {
                f"127.0.0.1:{bound_port}",
                f"localhost:{bound_port}",
                f"[::1]:{bound_port}",
            }
            if bound_port == 80:
                allowed_hosts.update({"127.0.0.1", "localhost", "[::1]"})
            if raw_host not in allowed_hosts:
                self._send_json(403, {"ok": False, "error": "invalid_host"})
                return False
            return True

        def _validate_origin(self) -> bool:
            origin = (self.headers.get("Origin") or "").strip()
            if not origin:
                return True
            try:
                parsed_origin = urllib.parse.urlparse(origin)
                origin_port = parsed_origin.port
                origin_host = parsed_origin.hostname
            except ValueError:
                self._send_json(403, {"ok": False, "error": "invalid_origin"})
                return False
            bound_port = self._bound_port()
            if origin_port is None:
                origin_port = 80 if parsed_origin.scheme == "http" else (443 if parsed_origin.scheme == "https" else -1)
            if (
                parsed_origin.scheme != "http"
                or origin_host not in ALLOWED_LOOPBACK_HOSTS
                or origin_port != bound_port
            ):
                self._send_json(403, {"ok": False, "error": "invalid_origin"})
                return False
            return True

        def _cookie_token(self) -> str:
            raw_cookie = self.headers.get("Cookie", "")
            if not raw_cookie:
                return ""
            jar: http.cookies.SimpleCookie = http.cookies.SimpleCookie()
            try:
                jar.load(raw_cookie)
            except http.cookies.CookieError:
                return ""
            morsel = jar.get(SESSION_COOKIE_NAME)
            return morsel.value if morsel is not None else ""

        def _token_matches(self, candidate: str) -> bool:
            if not candidate:
                return False
            return secrets.compare_digest(candidate.encode("utf-8", errors="replace"), token_bytes)

        def _has_valid_header_token(self) -> bool:
            return self._token_matches(self.headers.get("X-Offload-Token", ""))

        def _has_valid_cookie_token(self) -> bool:
            return self._token_matches(self._cookie_token())

        def _require_api_auth(self) -> bool:
            if not self._validate_origin():
                return False
            if self._has_valid_header_token() or self._has_valid_cookie_token():
                return True
            self._send_json(403, {"ok": False, "error": "unauthorized"})
            return False

        def _require_csrf(self) -> bool:
            if not self._validate_origin():
                return False
            if not self._has_valid_header_token():
                self._send_json(403, {"ok": False, "error": "invalid_csrf_token"})
                return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            if not self._validate_host():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path in ("/favicon.svg", "/favicon.ico"):
                fav_bytes = _FAVICON_SVG.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
                self.send_header("Cache-Control", "public, max-age=86400")
                self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; sandbox")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(fav_bytes)))
                self.end_headers()
                self.wfile.write(fav_bytes)
                return

            if path in ("/", "/index.html"):
                q_token = (qs.get("token") or [""])[0]
                via_query = self._token_matches(q_token)
                if not (via_query or self._has_valid_header_token() or self._has_valid_cookie_token()):
                    self._send_forbidden_html(
                        "Authentication required. Open the tokenized URL printed by `offload.py ui`."
                    )
                    return
                req_nonce = secrets.token_urlsafe(16)
                req_page_bytes = render_dashboard_html(token, csp_nonce=req_nonce).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", build_csp_header(req_nonce))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                if via_query:
                    self.send_header(
                        "Set-Cookie",
                        f"{SESSION_COOKIE_NAME}={token}; HttpOnly; SameSite=Strict; Path=/",
                    )
                self.send_header("Content-Length", str(len(req_page_bytes)))
                self.end_headers()
                self.wfile.write(req_page_bytes)
                return

            if path.startswith("/api/"):
                if not self._require_api_auth():
                    return
                last_activity[0] = time.monotonic()

            if path == "/api/health":
                b_host, b_port = self.server.server_address[:2]
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "pid": os.getpid(),
                        "version": RUNNING_VERSION,
                        "host": str(b_host),
                        "port": int(b_port),
                    },
                )
                return

            if path == "/api/overview":
                win = (qs.get("window") or ["all"])[0]
                snap = collect_dashboard_snapshot(
                    window=win, state_dir=state_dir, log_dir=log_dir, config_dir=config_dir, cwd=cwd
                )
                self._send_json(200, snap)
                return

            if path == "/api/plugins":
                snap_p = _collect_plugins_snapshot(config_dir=config_dir, state_root=st_root)
                self._send_json(200, snap_p)
                return

            if path == "/api/jobs":
                try:
                    self._send_json(200, jobs.job_status(None))
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path.startswith("/api/jobs/"):
                job_id = urllib.parse.unquote(path[len("/api/jobs/"):]).strip("/")
                try:
                    self._send_json(200, jobs.job_result(job_id))
                except jobs.JobError as exc:
                    self._send_json(404, {"ok": False, "error": str(exc)})
                return

            if path == "/api/trace":
                import job_store

                name = (qs.get("name") or [""])[0]
                ldir = log_dir or job_store.LOG_DIR
                res = _read_trace_safe(ldir, name)
                if res is None:
                    self._send_json(404, {"ok": False, "error": "trace_not_found"})
                else:
                    self._send_json(200, res)
                return

            self._send_json(404, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._validate_host():
                return
            if not self._require_csrf():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path.startswith("/api/jobs/") and path.endswith("/cancel"):
                job_id = urllib.parse.unquote(path[len("/api/jobs/"):-len("/cancel")]).strip("/")
                try:
                    view = jobs.cancel_job(job_id)
                    self._send_json(200, view)
                except jobs.JobError as exc:
                    self._send_json(404, {"ok": False, "error": str(exc)})
                return

            if path.startswith("/api/reset/"):
                target = path[len("/api/reset/"):].strip("/")
                try:
                    res = reset_guardrail_state(target, state_dir=state_dir)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path in (
                "/api/plugins/install",
                "/api/plugins/add",
                "/api/plugins/rm",
                "/api/plugins/remove",
                "/api/plugins/update",
            ):
                self._send_json(
                    403,
                    {
                        "ok": False,
                        "error": "cli_only_mutation",
                        "message": "Remote plugin install, update, and removal are disabled over localhost HTTP; run `offload.py plugin add|update|rm` in your terminal.",
                    },
                )
                return

            if path == "/api/plugins/toggle":
                import plugin_registry as _pr

                try:
                    body = self._read_json_body()
                    pid = str(body.get("id") or "")
                    enabled = bool(body.get("enabled"))
                    res = _pr.set_plugin_enabled(
                        pid,
                        enabled,
                        config_dir=config_dir,
                        state_root=st_root,
                    )
                    self._send_json(200, res)
                except (_pr.PluginTamperedError, _pr.PluginYankedError) as exc:
                    self._send_json(403, {"ok": False, "error": str(exc)})
                except (ValueError, json.JSONDecodeError, _pr.PluginError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/update/prefs":
                try:
                    body = self._read_json_body()
                    mode_arg = body.get("mode") if "mode" in body else None
                    plugins_arg = body.get("plugins_auto_update") if "plugins_auto_update" in body else None
                    clear_snooze = bool(body.get("clear_snooze", False))
                    if mode_arg is None and plugins_arg is None and not clear_snooze:
                        raise ValueError("Provide mode, plugins_auto_update, or clear_snooze")
                    if mode_arg is not None and not isinstance(mode_arg, str):
                        raise ValueError("mode must be a string: auto | notify | off")
                    if plugins_arg is not None and not isinstance(plugins_arg, bool):
                        raise ValueError("plugins_auto_update must be a boolean")
                    pref_res = update_check.update_config_prefs(
                        mode=mode_arg,
                        plugins_auto_update=plugins_arg,
                        clear_snooze=clear_snooze,
                        config_path=backends.user_config_path(),
                    )
                    cfg_after = backends.load_user_config()
                    st_after = update_check.check_update_status(
                        running_version=RUNNING_VERSION,
                        launch_root=LAUNCH_ROOT,
                        state_dir=state_dir,
                        config=cfg_after,
                        trigger_async=None,
                        consume_notice=False,
                    )
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "update_check": pref_res["update_check"],
                            "update": st_after,
                        },
                    )
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/ui/prefs":
                try:
                    body = self._read_json_body()
                    auto_arg = body.get("auto_start") if "auto_start" in body else None
                    idle_arg = body.get("idle_shutdown_min") if "idle_shutdown_min" in body else None
                    port_arg = body.get("port") if "port" in body else None
                    if auto_arg is None and idle_arg is None and port_arg is None:
                        raise ValueError("Provide auto_start, idle_shutdown_min, or port")
                    res = update_ui_prefs(
                        auto_start=auto_arg,
                        idle_shutdown_min=idle_arg,
                        port=port_arg,
                        config_path=cfg_path_override,
                    )
                    last_activity[0] = time.monotonic()
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/ui/stop":
                self._send_json(200, {"ok": True, "stopping": True, "pid": os.getpid()})
                srv_ref = self.server

                def _delayed_stop() -> None:
                    time.sleep(0.12)
                    try:
                        srv_ref.shutdown()
                    except Exception:
                        pass

                threading.Thread(target=_delayed_stop, daemon=True).start()
                return

            if path == "/api/plugins/preset":
                import plugin_registry as _pr

                try:
                    body = self._read_json_body()
                    preset = str(body.get("preset") or "")
                    res = _pr.apply_preset(preset, config_dir=config_dir)
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError, _pr.PluginError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/feedback":
                try:
                    body = self._read_json_body()
                    res = submit_ui_feedback(
                        str(body.get("run_id") or ""),
                        str(body.get("direction") or ""),
                        target_key=body.get("target_key"),
                        scene=body.get("scene"),
                        gray=body.get("gray") if "gray" in body else None,
                        state_dir=state_dir,
                        config_path=cfg_path_override,
                    )
                    last_activity[0] = time.monotonic()
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/scores/reset":
                import routing_scores as _rs

                try:
                    body = self._read_json_body()
                    raw_all = body.get("all", False)
                    if not isinstance(raw_all, bool):
                        raise ValueError("all must be a boolean")
                    reset_all = raw_all
                    tk = str(body.get("target_key") or "").strip()
                    if not reset_all and not tk:
                        raise ValueError("Provide target_key or all=true")
                    res = _rs.reset_scores(None if reset_all else tk, state_dir=state_dir)
                    last_activity[0] = time.monotonic()
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/scores/unblock":
                import routing_scores as _rs

                try:
                    body = self._read_json_body()
                    tk = str(body.get("target_key") or "").strip()
                    if not tk:
                        raise ValueError("target_key is required")
                    res = _rs.unblock_flagship_leak(tk, state_dir=state_dir)
                    last_activity[0] = time.monotonic()
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/pools/update":
                try:
                    body = self._read_json_body()
                    res = update_role_pool_from_ui(
                        str(body.get("role") or ""),
                        body.get("candidates"),
                        config_path=cfg_path_override,
                    )
                    last_activity[0] = time.monotonic()
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/pools/smoke":
                try:
                    body = self._read_json_body()
                    res = run_ui_smoke_probe(
                        str(body.get("target") or ""),
                        timeout=body.get("timeout", 12),
                        config_path=cfg_path_override,
                    )
                    last_activity[0] = time.monotonic()
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/pools/discover":
                try:
                    body = self._read_json_body()
                    res = discover_safe_pool_candidates(
                        timeout=body.get("timeout", 8),
                        config_path=cfg_path_override,
                    )
                    last_activity[0] = time.monotonic()
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/routing/prefs":
                try:
                    body = self._read_json_body()
                    res = update_routing_prefs(
                        quality_demotion=body.get("quality_demotion"),
                        config_path=cfg_path_override,
                    )
                    last_activity[0] = time.monotonic()
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            self._send_json(404, {"ok": False, "error": "not_found"})

    server = http.server.ThreadingHTTPServer((host, int(port)), DashboardHandler)
    server._ao_last_activity = last_activity  # type: ignore[attr-defined]
    return server, token


def serve_dashboard(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    cwd: str | None = None,
    write_daemon_state: bool = False,
    state_dir: pathlib.Path | None = None,
    config_dir: pathlib.Path | None = None,
    idle_check_interval_s: float = 15.0,
) -> int:
    """Launch the local dashboard server until Ctrl+C, /api/ui/stop, or idle timeout."""
    srv_kw: dict[str, Any] = {"host": host, "port": port, "cwd": cwd}
    if write_daemon_state:
        srv_kw["csrf_token"] = _get_or_create_persistent_token(state_dir)
    if state_dir is not None:
        srv_kw["state_dir"] = state_dir
    if config_dir is not None:
        srv_kw["config_dir"] = config_dir
    server, token = create_dashboard_server(**srv_kw)
    bound_host, bound_port = server.server_address[:2]
    display_host = f"[{bound_host}]" if ":" in str(bound_host) else str(bound_host)
    url = f"http://{display_host}:{bound_port}/?token={token}"
    if write_daemon_state:
        _write_daemon_state(state_dir, pid=os.getpid(), host=str(bound_host), port=int(bound_port), token=token)
    print(f"agent-offload local dashboard running at {url} (Ctrl+C to stop)", flush=True)
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    stop_ev = threading.Event()
    last_act = getattr(server, "_ao_last_activity", None)

    def _idle_watchdog() -> None:
        while not stop_ev.wait(max(1.0, float(idle_check_interval_s))):
            try:
                cfg_override = _safe_read_json(config_dir / "config.json") if config_dir is not None else None
                idle_min = get_ui_prefs(cfg_override)["idle_shutdown_min"]
                if idle_min > 0 and isinstance(last_act, list) and (time.monotonic() - last_act[0]) >= idle_min * 60:
                    server.shutdown()
                    return
            except Exception:
                pass

    if isinstance(last_act, list):
        threading.Thread(target=_idle_watchdog, daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard stopped.", flush=True)
    finally:
        stop_ev.set()
        if write_daemon_state:
            _clear_daemon_state_if_owned(state_dir, os.getpid())
        server.server_close()
    return 0
