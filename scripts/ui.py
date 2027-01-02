#!/usr/bin/env python3
"""Zero-dependency on-demand local Web Dashboard for agent-offload (`offload.py ui`).

Serves a self-contained HTML/CSS/JS Control Plane over 127.0.0.1 using Python stdlib
`http.server`, delegating templates (`ui_template.py`), snapshots (`ui_snapshot.py`),
and fail-closed config/score mutations (`ui_control.py`) to flat sibling modules.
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
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import audit  # noqa: E402
import backends  # noqa: E402
import budget  # noqa: E402
import jobs  # noqa: E402
import platform_io  # noqa: E402
import role_pool  # noqa: E402
import scenes  # noqa: E402
import ui_auth  # noqa: E402
import ui_control  # noqa: E402
import ui_snapshot  # noqa: E402
import ui_template  # noqa: E402
import ui_workbench  # noqa: E402
import update_check  # noqa: E402

# Re-exported public & test-contract symbols (100% backward compatible)
from ui_control import (  # noqa: E402, F401
    DEFAULT_UI_AUTO_START,
    DEFAULT_UI_IDLE_SHUTDOWN_MIN,
    DEFAULT_UI_PORT,
    _atomic_write_text,
    _effective_forbidden_models,
    _load_config_at,
    _save_config_at,
    discover_safe_pool_candidates,
    get_ui_prefs,
    run_ui_smoke_probe,
    submit_ui_feedback,
    update_role_pool_from_ui,
    update_routing_prefs,
    update_ui_prefs,
)
from ui_snapshot import (  # noqa: E402, F401
    _cache_hit_pct,
    _collect_available_candidates,
    _collect_plugins_snapshot,
    _compute_breakdowns,
    _derive_state_root,
    _list_trace_files,
    _read_audit_events,
    _read_feedback_applied,
    _read_trace_safe,
    _safe_read_json,
    collect_dashboard_snapshot,
    compute_overview_verdict,
    reset_guardrail_state,
)
from ui_template import (  # noqa: E402, F401
    I18N,
    _DASHBOARD_TEMPLATE,
    _FAVICON_SVG,
    _UI_VERSION,
    _load_ui_version,
    build_csp_header,
    render_dashboard_html,
)

ALLOWED_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_UI_TOKEN_RE = re.compile(r"^[0-9a-fA-F]{16,128}$")
LAUNCH_ROOT = pathlib.Path(__file__).resolve().parent.parent
try:
    RUNNING_VERSION = update_check.read_disk_plugin_version(LAUNCH_ROOT) or _UI_VERSION
except Exception:
    RUNNING_VERSION = _UI_VERSION
SESSION_COOKIE_NAME = "offload_session"

def _is_test_env() -> bool:
    """Skip automatic background UI spawning during unit tests unless explicitly forced."""
    if os.environ.get("AGENT_OFFLOAD_NO_UI_AUTOSTART", "").strip().lower() in ("1", "true", "yes"):
        return True
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    if "unittest" in sys.modules:
        return True
    return False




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


def _local_probe_host(host: str) -> str:
    h = str(host or "127.0.0.1").strip()
    if h in ("", "0.0.0.0"):
        return "127.0.0.1"
    if h in ("::", "[::]"):
        return "::1"
    return h


def _write_daemon_state(
    state_dir: pathlib.Path | None,
    *,
    pid: int,
    host: str,
    port: int,
    token: str,
    lan: bool = False,
    tls: bool = False,
    tls_cert_sha256: str = "",
    public_url: str | None = None,
    trust_proxy: bool = False,
    allow_hosts: tuple[str, ...] = (),
) -> pathlib.Path:
    dpath = _ui_daemon_path(state_dir)
    probe_host = _local_probe_host(host)
    display_host = f"[{probe_host}]" if ":" in probe_host else probe_host
    scheme = "https" if tls else "http"
    proc_start, _ = platform_io.read_proc_identity(int(pid))
    payload = {
        "pid": int(pid),
        "host": str(host),
        "probe_host": probe_host,
        "port": int(port),
        "scheme": scheme,
        "token": str(token),
        "url": f"{scheme}://{display_host}:{int(port)}/?token={token}",
        "version": RUNNING_VERSION,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "lan": bool(lan),
        "tls": bool(tls),
        "tls_cert_sha256": str(tls_cert_sha256 or ""),
        "public_url": str(public_url) if public_url else None,
        "trust_proxy": bool(trust_proxy),
        "allow_hosts": list(allow_hosts),
        "proc_start": proc_start,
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


def _http_local_request(
    method: str,
    path: str,
    *,
    host: str,
    port: int,
    token: str,
    tls: bool = False,
    tls_cert_sha256: str = "",
    body: bytes | None = None,
    timeout: float = 0.45,
) -> tuple[int, dict[str, Any] | None]:
    conn = None
    probe_host = _local_probe_host(host)
    try:
        if tls:
            ctx = ui_auth.build_local_probe_ssl_context()
            conn = http.client.HTTPSConnection(probe_host, int(port), timeout=timeout, context=ctx)
            conn.connect()
            if tls_cert_sha256:
                peer_der = conn.sock.getpeercert(binary_form=True) if conn.sock is not None else None
                if not secrets.compare_digest(ui_auth.compute_der_sha256(peer_der), str(tls_cert_sha256)):
                    return 0, None
        else:
            conn = http.client.HTTPConnection(probe_host, int(port), timeout=timeout)
        headers: dict[str, str] = {"X-Offload-Token": str(token)}
        if body is not None:
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(body))
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = None
        return int(resp.status), parsed if isinstance(parsed, dict) else None
    except Exception:
        return 0, None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _http_health_check(
    host: str,
    port: int,
    token: str,
    timeout: float = 0.45,
    *,
    tls: bool = False,
    tls_cert_sha256: str = "",
) -> dict[str, Any] | None:
    status, data = _http_local_request(
        "GET",
        "/api/health",
        host=host,
        port=port,
        token=token,
        tls=tls,
        tls_cert_sha256=tls_cert_sha256,
        timeout=timeout,
    )
    if status == 200 and isinstance(data, dict) and data.get("ok") is True:
        return data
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
    """Check whether the single-instance dashboard daemon is alive and healthy."""
    import job_store

    sdir = state_dir or job_store.STATE_DIR
    dpath = _ui_daemon_path(sdir)
    info = _safe_read_json(dpath)
    if not info:
        return {"running": False, "state_path": str(dpath)}
    pid = int(info.get("pid") or 0)
    host = str(info.get("host") or "127.0.0.1")
    probe_host = str(info.get("probe_host") or _local_probe_host(host))
    port = int(info.get("port") or 0)
    token = str(info.get("token") or "")
    tls = bool(info.get("tls", False))
    tls_sha = str(info.get("tls_cert_sha256") or "")
    lan = bool(info.get("lan", False))
    pub_url = info.get("public_url")
    trust_proxy = bool(info.get("trust_proxy", False))
    allow_hosts = tuple(info.get("allow_hosts") or ())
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
    health = _http_health_check(probe_host, port, token, timeout=timeout, tls=tls, tls_cert_sha256=tls_sha)
    if not health:
        return {"running": False, "pid": pid, "port": port, "unresponsive": True, "state_path": str(dpath)}
    display_host = f"[{probe_host}]" if ":" in probe_host else probe_host
    scheme = "https" if tls else "http"
    ver = str(health.get("version") or info.get("version") or "")
    eff_port = int(health.get("port") or port)
    mobile_url: str | None = None
    if lan or pub_url:
        try:
            km = ui_auth.WebKeyManager(sdir, ensure_key=False)
            pub_info = ui_auth.validate_public_url(pub_url) if pub_url else None
            mobile_url = ui_auth.build_mobile_bootstrap_url(
                listen_cfg={
                    "lan": lan,
                    "tls": tls,
                    "public_info": pub_info,
                    "allow_hosts": allow_hosts,
                    "lan_ips": tuple(ui_auth.detect_local_lan_ips()) if lan else (),
                },
                bound_port=eff_port,
                key_bytes=km.get_key_bytes(),
            )
        except Exception:
            mobile_url = None
    return {
        "running": True,
        "pid": int(health.get("pid") or pid),
        "host": host,
        "probe_host": probe_host,
        "port": eff_port,
        "scheme": scheme,
        "token": token,
        "url": f"{scheme}://{display_host}:{eff_port}/?token={token}",
        "mobile_url": mobile_url,
        "lan": lan,
        "tls": tls,
        "public_url": pub_url,
        "trust_proxy": trust_proxy,
        "allow_hosts": list(allow_hosts),
        "version": ver,
        "stale": bool(ver and ver != RUNNING_VERSION),
        "started_at": info.get("started_at"),
        "state_path": str(dpath),
    }


def stop_dashboard_daemon(*, state_dir: pathlib.Path | None = None, timeout: float = 2.5) -> dict[str, Any]:
    """Gracefully stop the running single-instance dashboard daemon (TLS/LAN & PID-identity safe)."""
    dpath = _ui_daemon_path(state_dir)
    info = _safe_read_json(dpath)
    if not info:
        return {"ok": True, "stopped": False, "was_running": False}
    pid = int(info.get("pid") or 0)
    host = str(info.get("probe_host") or _local_probe_host(str(info.get("host") or "127.0.0.1")))
    port = int(info.get("port") or 0)
    token = str(info.get("token") or "")
    tls = bool(info.get("tls", False))
    tls_sha = str(info.get("tls_cert_sha256") or "")
    recorded_start = info.get("proc_start")
    was_alive = pid > 0 and platform_io.pid_alive(pid)
    if was_alive and port > 0 and token:
        _http_local_request(
            "POST",
            "/api/ui/stop",
            host=host,
            port=port,
            token=token,
            tls=tls,
            tls_cert_sha256=tls_sha,
            body=b"{}",
            timeout=0.8,
        )
    deadline = time.monotonic() + max(0.3, timeout)
    while was_alive and time.monotonic() < deadline:
        if not platform_io.pid_alive(pid):
            break
        time.sleep(0.08)
    if was_alive and platform_io.pid_alive(pid):
        cur_start, _ = platform_io.read_proc_identity(pid)
        if recorded_start and cur_start and str(cur_start) == str(recorded_start):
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


def rotate_dashboard_web_key(*, state_dir: pathlib.Path | None = None) -> dict[str, Any]:
    """Rotate the remote high-entropy Web Key (notifying live daemon if running)."""
    import job_store

    sdir = state_dir or job_store.STATE_DIR
    dpath = _ui_daemon_path(sdir)
    info = _safe_read_json(dpath)
    if info:
        pid = int(info.get("pid") or 0)
        if pid > 0 and platform_io.pid_alive(pid):
            status, data = _http_local_request(
                "POST",
                "/api/ui/rotate-key",
                host=str(info.get("probe_host") or _local_probe_host(str(info.get("host") or "127.0.0.1"))),
                port=int(info.get("port") or 0),
                token=str(info.get("token") or ""),
                tls=bool(info.get("tls", False)),
                tls_cert_sha256=str(info.get("tls_cert_sha256") or ""),
                body=b"{}",
                timeout=1.5,
            )
            if status == 200 and isinstance(data, dict) and data.get("ok"):
                return data
            if status == 403 and isinstance(data, dict):
                return data
    try:
        km = ui_auth.WebKeyManager(sdir, ensure_key=False)
        km.rotate_key()
        return {"ok": True, "rotated": True, "key_source": km.key_source, "mobile_url": None}
    except PermissionError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def ensure_dashboard_running(
    *,
    host: str = "127.0.0.1",
    port: int | None = None,
    cwd: str | None = None,
    state_dir: pathlib.Path | None = None,
    config: dict[str, Any] | None = None,
    force: bool = False,
    wait_ready: bool = True,
    lan: bool = False,
    tls_cert: str | None = None,
    tls_key: str | None = None,
    public_url: str | None = None,
    trust_proxy: bool = False,
    allow_hosts: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Ensure exactly one detached dashboard daemon is running (restarts cleanly on mode mismatch)."""
    listen_cfg = ui_auth.validate_listen_config(
        host=host,
        lan=lan,
        tls_cert=tls_cert,
        tls_key=tls_key,
        public_url=public_url,
        trust_proxy=trust_proxy,
        allow_hosts=allow_hosts,
    )
    eff_host = listen_cfg["host"]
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
    if listen_cfg["lan"] or listen_cfg["public_info"] is not None:
        # Fail fast on weak AGENT_OFFLOAD_WEB_KEY before spawning child
        ui_auth.WebKeyManager(sdir, ensure_key=True)

    lock_path = sdir / "ui_daemon.lock"
    with platform_io.file_lock(lock_path):
        st = probe_dashboard_daemon(state_dir=sdir)
        if st.get("running"):
            mode_matches = (
                bool(st.get("lan", False)) == bool(listen_cfg["lan"])
                and bool(st.get("tls", False)) == bool(listen_cfg["tls"])
                and (st.get("public_url") or None) == (listen_cfg["public_url"] or None)
                and bool(st.get("trust_proxy", False)) == bool(listen_cfg["trust_proxy"])
                and tuple(st.get("allow_hosts") or ()) == tuple(listen_cfg["allow_hosts"])
                and (port is None or int(st.get("port") or 0) == int(port))
            )
            if mode_matches:
                st["reused"] = True
                st["auto_start"] = prefs["auto_start"]
                return st
            stop_dashboard_daemon(state_dir=sdir)

        target_port = int(port) if port is not None else int(prefs["port"])
        bound_port = _pick_available_port(eff_host, target_port)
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
            str(eff_host),
            "--port",
            str(bound_port),
        ]
        if listen_cfg["lan"]:
            cmd.append("--lan")
        if listen_cfg["tls_cert"] and listen_cfg["tls_key"]:
            cmd.extend(["--tls-cert", str(listen_cfg["tls_cert"]), "--tls-key", str(listen_cfg["tls_key"])])
        if listen_cfg["public_url"]:
            cmd.extend(["--public-url", str(listen_cfg["public_url"])])
        if listen_cfg["trust_proxy"]:
            cmd.append("--trust-proxy")
        for ah in listen_cfg["allow_hosts"]:
            cmd.extend(["--allow-host", str(ah)])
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
                "host": eff_host,
                "port": bound_port,
                "lan": listen_cfg["lan"],
                "tls": listen_cfg["tls"],
                "public_url": listen_cfg["public_url"],
                "auto_start": prefs["auto_start"],
            }

        deadline = time.monotonic() + 3.5
        while time.monotonic() < deadline:
            cur = probe_dashboard_daemon(state_dir=sdir, timeout=0.45)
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
            "host": eff_host,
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
        # Fast path: skip locking/spawning only if PID is alive AND proc_start matches (guards PID reuse)
        info = _safe_read_json(_ui_daemon_path())
        pid = int(info.get("pid") or 0) if info else 0
        if pid > 0 and platform_io.pid_alive(pid):
            rec_start = info.get("proc_start") if isinstance(info, dict) else None
            if rec_start:
                cur_start, _ = platform_io.read_proc_identity(pid)
                if cur_start and str(cur_start) == str(rec_start):
                    return
            else:
                return
        ensure_dashboard_running(cwd=cwd, config=config, force=False, wait_ready=False)
    except Exception:
        return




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




def create_dashboard_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    state_dir: pathlib.Path | None = None,
    log_dir: pathlib.Path | None = None,
    config_dir: pathlib.Path | None = None,
    cwd: str | None = None,
    csrf_token: str | None = None,
    lan: bool = False,
    tls_cert: str | None = None,
    tls_key: str | None = None,
    public_url: str | None = None,
    trust_proxy: bool = False,
    allow_hosts: tuple[str, ...] = (),
    web_key_env: dict[str, str] | None = None,
    policy_path: pathlib.Path | None = None,
    playground_runner_fn: Any = None,
    doctor_fn: Any = None,
    resume_job_fn: Any = None,
    away_mode: bool = False,
) -> tuple[http.server.ThreadingHTTPServer, str]:
    """Create a loopback-default or opt-in dual-mode LAN/TLS/proxy dashboard server."""
    import job_store

    listen_cfg = ui_auth.validate_listen_config(
        host=host,
        lan=lan,
        tls_cert=tls_cert,
        tls_key=tls_key,
        public_url=public_url,
        trust_proxy=trust_proxy,
        allow_hosts=allow_hosts,
        env=web_key_env,
    )
    eff_host = listen_cfg["host"]
    tls_ctx = None
    tls_cert_sha256 = ""
    if listen_cfg["tls"]:
        tls_ctx, tls_cert_sha256 = ui_auth.build_tls_context(listen_cfg["tls_cert"], listen_cfg["tls_key"])

    eff_state_dir = state_dir or job_store.STATE_DIR
    remote_enabled = bool(listen_cfg["lan"] or listen_cfg["public_info"] is not None or listen_cfg["trust_proxy"])
    away_enabled = bool(
        away_mode
        or str(os.environ.get("AGENT_OFFLOAD_AWAY_MODE", "")).strip().lower() in ("1", "true", "yes")
    )
    key_mgr = ui_auth.WebKeyManager(
        eff_state_dir,
        env=web_key_env,
        ensure_key=remote_enabled,
    )
    rate_limiter = ui_auth.AuthRateLimiter()
    away_rate_limiter = ui_auth.AuthRateLimiter()

    token = csrf_token or secrets.token_hex(16)
    token_bytes = token.encode("utf-8")
    st_root = _derive_state_root(state_dir)
    last_activity = [time.monotonic()]
    cfg_path_override = (config_dir / "config.json") if config_dir is not None else None
    policy_path_override = policy_path or ((config_dir / "guard_policy.json") if config_dir is not None else None)
    playground_sem = threading.Semaphore(2)
    doctor_cache_lock = threading.Lock()
    doctor_run_lock = threading.Lock()
    doctor_cache: dict[str, Any] = {"ts": 0.0, "force_ts": 0.0, "mcp": False, "report": None}
    tokenless_local_ok = ui_auth.tokenless_loopback_allowed(
        lan=listen_cfg["lan"],
        trust_proxy=listen_cfg["trust_proxy"],
        public_info=listen_cfg["public_info"],
    )

    class DashboardHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: Any, *, extra_headers: list[tuple[str, str]] | None = None) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            for hk, hv in extra_headers or ():
                self.send_header(hk, hv)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_json_ctx(self, code: int, payload: Any, *, access_context: str) -> None:
            out = ui_auth.redact_remote_payload(payload) if access_context == "remote" else payload
            self._send_json(code, out)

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

        def _read_json_body(self, max_bytes: int = 65536, *, require_json_ct: bool = False) -> dict[str, Any]:
            if require_json_ct:
                ct = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if ct != "application/json":
                    raise ValueError("json_content_type_required")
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

        def _peer_ip(self) -> str:
            return str(self.client_address[0] if self.client_address else "").strip()

        def _client_ip_for_rl(self) -> str:
            return ui_auth.extract_client_ip(
                self._peer_ip(), self.headers, trust_proxy=listen_cfg["trust_proxy"]
            )

        def _is_https_request(self) -> bool:
            if listen_cfg["tls"]:
                return True
            pub = listen_cfg["public_info"]
            if isinstance(pub, dict) and pub.get("is_https"):
                return True
            if listen_cfg["trust_proxy"] and ui_auth.is_loopback_ip(self._peer_ip()):
                xfp = (self.headers.get("X-Forwarded-Proto") or "").split(",", 1)[0].strip().lower()
                if xfp == "https":
                    return True
            return False

        def _remote_cookie_header(self, val: str, *, max_age: int) -> str:
            parts = [
                f"{ui_auth.REMOTE_SESSION_COOKIE_NAME}={val}",
                "HttpOnly",
                "SameSite=Strict",
                "Path=/",
                f"Max-Age={int(max_age)}",
            ]
            if self._is_https_request():
                parts.append("Secure")
            return "; ".join(parts)

        def _validate_host(self) -> bool:
            host_headers = self.headers.get_all("Host") or []
            if len(host_headers) != 1:
                self._send_json(403, {"ok": False, "error": "invalid_host"})
                return False
            ok, hostname = ui_auth.is_allowed_host_header(
                host_headers[0],
                bound_port=self._bound_port(),
                is_tls=listen_cfg["tls"],
                lan=listen_cfg["lan"],
                public_info=listen_cfg["public_info"],
                allow_hosts=listen_cfg["allow_hosts"],
                lan_ips=listen_cfg["lan_ips"],
            )
            if not ok:
                self._send_json(403, {"ok": False, "error": "invalid_host"})
                return False
            self._validated_host_hostname = hostname
            return True

        def _validate_origin(self) -> bool:
            origin = (self.headers.get("Origin") or "").strip()
            if not origin:
                return True
            ok = ui_auth.is_allowed_origin_header(
                origin,
                bound_port=self._bound_port(),
                is_tls=listen_cfg["tls"],
                lan=listen_cfg["lan"],
                public_info=listen_cfg["public_info"],
                allow_hosts=listen_cfg["allow_hosts"],
                lan_ips=listen_cfg["lan_ips"],
            )
            if not ok:
                self._send_json(403, {"ok": False, "error": "invalid_origin"})
                return False
            return True

        def _is_loopback_client(self) -> bool:
            return ui_auth.is_loopback_ip(self._peer_ip())

        def _is_direct_loopback_page_request(self, q_token: str) -> bool:
            """Allow tokenless GET / ONLY in pure default loopback mode (never with --lan/proxy)."""
            if not tokenless_local_ok:
                return False
            if q_token:
                return False
            if not self._is_loopback_client():
                return False
            if ui_auth.has_proxy_headers(self.headers):
                return False
            sec_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if sec_site == "cross-site":
                return False
            return True

        def _get_cookie(self, name: str) -> str:
            raw_cookie = self.headers.get("Cookie", "")
            if not raw_cookie:
                return ""
            jar: http.cookies.SimpleCookie = http.cookies.SimpleCookie()
            try:
                jar.load(raw_cookie)
            except http.cookies.CookieError:
                return ""
            morsel = jar.get(name)
            return morsel.value if morsel is not None else ""

        def _cookie_token(self) -> str:
            return self._get_cookie(SESSION_COOKIE_NAME)

        def _remote_session_cookie(self) -> str:
            return self._get_cookie(ui_auth.REMOTE_SESSION_COOKIE_NAME)

        def _bearer_token(self) -> str:
            auth_h = (self.headers.get("Authorization") or "").strip()
            if auth_h.lower().startswith("bearer "):
                return auth_h[7:].strip()
            return ""

        def _token_matches(self, candidate: str) -> bool:
            if not candidate:
                return False
            return secrets.compare_digest(candidate.encode("utf-8", errors="replace"), token_bytes)

        def _has_valid_header_token(self) -> bool:
            return self._token_matches(self.headers.get("X-Offload-Token", ""))

        def _has_valid_cookie_token(self) -> bool:
            return self._token_matches(self._cookie_token())

        def _verify_bearer_web_key(self) -> tuple[bool, int]:
            """Verify Bearer web_key under shared IP rate limiter. Returns `(ok, retry_after_if_429)`."""
            bearer = self._bearer_token()
            if not bearer:
                return False, 0
            client_ip = self._client_ip_for_rl()
            allowed, retry = rate_limiter.check(client_ip)
            if not allowed:
                return False, retry
            key_bytes = key_mgr.get_key_bytes()
            if key_bytes and secrets.compare_digest(bearer.encode("utf-8", errors="replace"), key_bytes):
                rate_limiter.record_success(client_ip)
                return True, 0
            retry_now = rate_limiter.record_failure(client_ip)
            return False, retry_now

        def _base_access_context(self) -> str:
            return ui_auth.classify_access_context(
                peer_addr=self._peer_ip(),
                host_hostname=getattr(self, "_validated_host_hostname", ""),
                headers=self.headers,
                used_remote_auth=False,
            )

        def _require_api_auth(self) -> tuple[bool, str]:
            if not self._validate_origin():
                return False, ""
            base_ctx = self._base_access_context()
            if base_ctx == "local":
                if self._has_valid_header_token() or self._has_valid_cookie_token():
                    return True, "local"
            # Remote session cookie (valid in remote context or if local explicitly uses remote cookie)
            rem_ok, _rem_csrf = ui_auth.verify_remote_session(
                self._remote_session_cookie(), key_mgr.get_key_bytes()
            )
            if rem_ok:
                return True, "remote"
            # Headless Authorization: Bearer <web_key>
            if self._bearer_token():
                b_ok, retry = self._verify_bearer_web_key()
                if b_ok:
                    return True, "remote"
                if retry > 0:
                    self._send_json(429, {"ok": False, "error": "rate_limited", "retry_after_sec": retry})
                    return False, ""
            self._send_json(403, {"ok": False, "error": "unauthorized"})
            return False, ""

        def _require_csrf(self) -> tuple[bool, str]:
            if not self._validate_origin():
                return False, ""
            base_ctx = self._base_access_context()
            if base_ctx == "local" and self._has_valid_header_token():
                return True, "local"
            # Remote cookie + derived CSRF token
            rem_ok, rem_csrf = ui_auth.verify_remote_session(
                self._remote_session_cookie(), key_mgr.get_key_bytes()
            )
            if rem_ok:
                hdr_tok = (self.headers.get("X-Offload-Token") or "").strip()
                if hdr_tok and secrets.compare_digest(hdr_tok, rem_csrf):
                    return True, "remote"
                self._send_json(403, {"ok": False, "error": "invalid_csrf_token"})
                return False, ""
            # Headless Authorization: Bearer <web_key>
            if self._bearer_token():
                b_ok, retry = self._verify_bearer_web_key()
                if b_ok:
                    return True, "remote"
                if retry > 0:
                    self._send_json(429, {"ok": False, "error": "rate_limited", "retry_after_sec": retry})
                    return False, ""
            self._send_json(403, {"ok": False, "error": "invalid_csrf_token"})
            return False, ""

        def _enforce_endpoint_policy(self, method: str, path: str, access_context: str) -> bool:
            tier = ui_auth.resolve_endpoint_tier(method, path)
            if tier == "cli_only":
                self._send_json(
                    403,
                    {
                        "ok": False,
                        "error": "cli_only_mutation",
                        "message": "This operation is disabled over HTTP; run the corresponding `offload.py` command in your terminal.",
                    },
                )
                return False
            if tier == "local_only" and access_context == "remote":
                self._send_json(
                    403,
                    {
                        "ok": False,
                        "error": "remote_privilege_locked",
                        "required_context": "local",
                        "message": "High-risk host, backend, policy, and security controls are locked to localhost (127.0.0.1).",
                    },
                )
                return False
            return True

        def _build_remote_access_summary(self, access_context: str) -> dict[str, Any]:
            key_bytes = key_mgr.get_key_bytes()
            mobile_url = (
                ui_auth.build_mobile_bootstrap_url(
                    listen_cfg=listen_cfg,
                    bound_port=self._bound_port(),
                    key_bytes=key_bytes,
                )
                if access_context == "local"
                else None
            )
            return {
                "lan": bool(listen_cfg["lan"]),
                "tls": bool(listen_cfg["tls"]),
                "public_url": listen_cfg["public_url"],
                "trust_proxy": bool(listen_cfg["trust_proxy"]),
                "allow_hosts": list(listen_cfg["allow_hosts"]),
                "lan_ips": list(listen_cfg["lan_ips"]) if access_context == "local" else [],
                "has_web_key": bool(key_bytes),
                "key_source": key_mgr.key_source,
                "mobile_url": mobile_url,
                "port": self._bound_port(),
            }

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
                base_ctx = self._base_access_context()
                q_token = (qs.get("token") or [""])[0]
                q_ticket = (qs.get("ticket") or [""])[0]

                if base_ctx == "local":
                    via_query = self._token_matches(q_token)
                    loopback_direct = self._is_direct_loopback_page_request(q_token)
                    if via_query or loopback_direct or self._has_valid_header_token() or self._has_valid_cookie_token():
                        req_nonce = secrets.token_urlsafe(16)
                        req_page_bytes = render_dashboard_html(token, csp_nonce=req_nonce).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Content-Security-Policy", build_csp_header(req_nonce))
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.send_header("X-Frame-Options", "DENY")
                        self.send_header("Referrer-Policy", "no-referrer")
                        if via_query or loopback_direct:
                            sec_flag = "; Secure" if self._is_https_request() else ""
                            self.send_header(
                                "Set-Cookie",
                                f"{SESSION_COOKIE_NAME}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000{sec_flag}",
                            )
                        self.send_header("Content-Length", str(len(req_page_bytes)))
                        self.end_headers()
                        self.wfile.write(req_page_bytes)
                        return
                    # Local context without valid local token: if remote mode is not active, keep 403 behavior
                    if not remote_enabled:
                        self._send_forbidden_html(
                            "Authentication required. Open the tokenized URL printed by `offload.py ui`."
                        )
                        return

                # Remote context (or local falling through to remote session when remote mode active)
                rem_ok, rem_csrf = ui_auth.verify_remote_session(
                    self._remote_session_cookie(), key_mgr.get_key_bytes()
                )
                req_nonce = secrets.token_urlsafe(16)
                if rem_ok and not q_ticket:
                    req_page_bytes = render_dashboard_html(rem_csrf, csp_nonce=req_nonce).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Security-Policy", build_csp_header(req_nonce))
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("X-Frame-Options", "DENY")
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.send_header("Content-Length", str(len(req_page_bytes)))
                    self.end_headers()
                    self.wfile.write(req_page_bytes)
                    return

                # Unauthenticated remote GET / (or ?ticket= bootstrap): render Login Gate (never redeems on GET/HEAD)
                login_bytes = ui_auth.render_remote_login_html(
                    csp_nonce=req_nonce,
                    ticket=q_ticket,
                    version=RUNNING_VERSION,
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", build_csp_header(req_nonce))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Length", str(len(login_bytes)))
                self.end_headers()
                self.wfile.write(login_bytes)
                return

            access_context = "local"
            if path.startswith("/api/"):
                authed, access_context = self._require_api_auth()
                if not authed:
                    return
                if not self._enforce_endpoint_policy("GET", path, access_context):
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
                        "access_context": access_context,
                        "lan": bool(listen_cfg["lan"]),
                        "tls": bool(listen_cfg["tls"]),
                    },
                )
                return

            if path == "/api/overview":
                win = (qs.get("window") or ["all"])[0]
                snap = collect_dashboard_snapshot(
                    window=win, state_dir=state_dir, log_dir=log_dir, config_dir=config_dir, cwd=cwd
                )
                snap["access_context"] = access_context
                snap["privilege_locks"] = {
                    "local_only_locked": access_context == "remote",
                    "locked_actions": list(ui_auth.LOCKED_REMOTE_ACTION_GROUPS) if access_context == "remote" else [],
                }
                snap["remote_access"] = self._build_remote_access_summary(access_context)
                if access_context == "remote":
                    import peer_offload as _po
                    import routing_attribution as _ra
                    import ui_polish as _up

                    snap["snippets"] = {}
                    snap["peers"] = _po.collect_peers_ui_summary(
                        user_config=ui_control._load_config_at(cfg_path_override),
                        access_context="remote",
                    )
                    snap["host_status"] = _up.collect_host_status(
                        cwd=cwd,
                        config_dir=config_dir,
                        access_context="remote",
                    )
                    snap["storage_stats"] = _up.collect_storage_stats(
                        state_dir=eff_state_dir,
                        log_dir=log_dir,
                        config_path=cfg_path_override,
                        access_context="remote",
                    )
                    if isinstance(snap.get("session_hygiene"), dict):
                        _sh_orig = snap["session_hygiene"]
                        snap["session_hygiene"] = {
                            "config": _sh_orig.get("config") or {},
                            "capabilities": _sh_orig.get("capabilities") or {},
                            "counts": _sh_orig.get("counts") or {},
                            "backup_total_bytes": int(_sh_orig.get("backup_total_bytes") or 0),
                            "db_path": "<redacted>",
                            "backups_dir": "<redacted>",
                            "sessions": [],
                            "unmanaged": [],
                            "remote_redacted": True,
                        }
                    if isinstance(snap.get("council_runs"), list):
                        snap["council_runs"] = ui_auth.redact_remote_payload(snap["council_runs"])
                        for _cr in snap["council_runs"]:
                            if isinstance(_cr, dict):
                                if _cr.get("repo"):
                                    _cr["repo"] = _up._short_hash(str(_cr["repo"]), "repo")
                                for _cm in _cr.get("members") or []:
                                    if isinstance(_cm, dict):
                                        _cm["trace_name"] = ""
                    if isinstance(snap.get("anomalies"), list):
                        snap["anomalies"] = [_ra.sanitize_anomaly_for_remote(a) for a in snap["anomalies"]]
                    for _sr in snap.get("slo_rows") or []:
                        if isinstance(_sr, dict) and isinstance(_sr.get("anomaly"), dict):
                            _sr["anomaly"] = _ra.sanitize_anomaly_for_remote(_sr["anomaly"])
                self._send_json_ctx(200, snap, access_context=access_context)
                return

            if path == "/api/optimize/plan":
                try:
                    plan = ui_control.compute_optimize_plan(
                        cwd=cwd,
                        state_dir=state_dir,
                        config_path=cfg_path_override,
                    )
                    if access_context == "remote" and isinstance(plan, dict):
                        import routing_attribution as _ra

                        plan = dict(plan)
                        if isinstance(plan.get("anomalies"), list):
                            plan["anomalies"] = [_ra.sanitize_anomaly_for_remote(a) for a in plan["anomalies"]]
                        if isinstance(plan.get("advisories"), list):
                            plan["advisories"] = [_ra.sanitize_anomaly_for_remote(a) for a in plan["advisories"]]
                    self._send_json_ctx(200, plan, access_context=access_context)
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/optimize/history":
                try:
                    raw_lim = (qs.get("limit") or ["30"])[0]
                    try:
                        lim = max(1, min(200, int(raw_lim)))
                    except (TypeError, ValueError):
                        lim = 30
                    hist = ui_control.get_optimization_history_from_ui(
                        limit=lim,
                        state_dir=state_dir,
                        config_path=cfg_path_override,
                    )
                    self._send_json_ctx(200, hist, access_context=access_context)
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/plugins":
                snap_p = _collect_plugins_snapshot(config_dir=config_dir, state_root=st_root)
                self._send_json_ctx(200, snap_p, access_context=access_context)
                return

            if path == "/api/jobs":
                try:
                    self._send_json_ctx(200, jobs.job_status(None), access_context=access_context)
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path.startswith("/api/jobs/"):
                job_id = urllib.parse.unquote(path[len("/api/jobs/"):]).strip("/")
                try:
                    self._send_json_ctx(200, jobs.job_result(job_id), access_context=access_context)
                except jobs.JobError as exc:
                    self._send_json(404, {"ok": False, "error": str(exc)})
                return

            if path == "/api/config/workbench":
                try:
                    wb = ui_workbench.collect_workbench_config(
                        config_path=cfg_path_override,
                        policy_path=policy_path_override,
                    )
                    self._send_json_ctx(200, wb, access_context=access_context)
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/config/export":
                try:
                    import ui_polish as _up

                    exp = _up.export_sanitized_config(
                        config_path=cfg_path_override,
                        policy_path=policy_path_override,
                        access_context=access_context,
                    )
                    self._send_json_ctx(200, exp, access_context=access_context)
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/doctor":
                try:
                    import doctor as _doctor

                    force_flag = (qs.get("force") or ["0"])[0] in ("1", "true", "yes")
                    want_mcp = ((qs.get("mcp") or ["0"])[0] in ("1", "true", "yes")) and (access_context == "local")

                    def _check_doc_cache() -> dict[str, Any] | None:
                        now_m = time.monotonic()
                        with doctor_cache_lock:
                            if (
                                doctor_cache["report"] is not None
                                and doctor_cache["mcp"] == want_mcp
                                and (not force_flag or (now_m - doctor_cache["force_ts"]) < 2.0)
                                and (now_m - doctor_cache["ts"]) < 10.0
                            ):
                                return doctor_cache["report"]
                        return None

                    report = _check_doc_cache()
                    if report is None:
                        with doctor_run_lock:
                            report = _check_doc_cache()
                            if report is None:
                                run_doc = doctor_fn or _doctor.run_doctor
                                report = run_doc(cwd=cwd, mcp_self_test=want_mcp, timeout=4.0)
                                with doctor_cache_lock:
                                    doctor_cache["report"] = report
                                    doctor_cache["mcp"] = want_mcp
                                    doctor_cache["ts"] = time.monotonic()
                                    if force_flag:
                                        doctor_cache["force_ts"] = doctor_cache["ts"]
                    out_doc = dict(report) if isinstance(report, dict) else report
                    if access_context == "remote" and isinstance(out_doc, dict):
                        for pk in ("config_path", "state_dir", "cwd"):
                            if pk in out_doc:
                                out_doc[pk] = ui_auth.redact_remote_text(str(out_doc[pk] or ""))
                                if out_doc[pk].startswith("/") or (len(out_doc[pk]) > 2 and out_doc[pk][1] == ":"):
                                    out_doc[pk] = "<redacted>"
                    self._send_json_ctx(200, out_doc, access_context=access_context)
                except Exception as exc:
                    self._send_json_ctx(
                        500,
                        {"ok": False, "error": "doctor_failed" if access_context == "remote" else str(exc)},
                        access_context=access_context,
                    )
                return

            if path == "/api/trace":
                name = (qs.get("name") or [""])[0]
                ldir = log_dir or job_store.LOG_DIR
                res = _read_trace_safe(ldir, name)
                if res is None:
                    self._send_json(404, {"ok": False, "error": "trace_not_found"})
                else:
                    self._send_json(200, res)
                return

            if path == "/api/sessions/detail":
                try:
                    import session_hygiene as _sh

                    skey = (qs.get("key") or [""])[0].strip()
                    if not skey:
                        self._send_json(400, {"ok": False, "error": "missing_key"})
                        return
                    det = _sh.get_session_detail(skey, include_backup=True, state_root=eff_state_dir)
                    if det is None:
                        self._send_json(404, {"ok": False, "error": "session_not_found"})
                        return
                    self._send_json(200, {"ok": True, "session": det})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            self._send_json(404, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._validate_host():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            # Public auth routes (strict Origin + Content-Type: application/json + IP rate-limit)
            if path == "/api/auth/login":
                if not self._validate_origin():
                    return
                client_ip = self._client_ip_for_rl()
                allowed, retry = rate_limiter.check(client_ip)
                if not allowed:
                    self._send_json(429, {"ok": False, "error": "rate_limited", "retry_after_sec": retry})
                    return
                try:
                    body = self._read_json_body(max_bytes=4096, require_json_ct=True)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                key_bytes = key_mgr.get_key_bytes()
                if not key_bytes:
                    self._send_json(403, {"ok": False, "error": "remote_auth_not_configured"})
                    return
                raw_ticket = str(body.get("ticket") or "").strip()
                raw_key = str(body.get("key") or "").strip()
                matched = False
                if raw_ticket:
                    matched = ui_auth.verify_bootstrap_ticket(raw_ticket, key_bytes)
                elif raw_key:
                    matched = secrets.compare_digest(raw_key.encode("utf-8", errors="replace"), key_bytes)
                if not matched:
                    retry_now = rate_limiter.record_failure(client_ip)
                    if retry_now > 0:
                        self._send_json(429, {"ok": False, "error": "rate_limited", "retry_after_sec": retry_now})
                    else:
                        self._send_json(403, {"ok": False, "error": "invalid_credentials"})
                    return
                rate_limiter.record_success(client_ip)
                cookie_val, _csrf = ui_auth.mint_remote_session(key_bytes)
                self._send_json(
                    200,
                    {"ok": True, "access_context": "remote"},
                    extra_headers=[
                        ("Set-Cookie", self._remote_cookie_header(cookie_val, max_age=ui_auth.REMOTE_SESSION_TTL_SEC))
                    ],
                )
                return

            if path == "/api/auth/logout":
                if not self._validate_origin():
                    return
                self._send_json(
                    200,
                    {"ok": True},
                    extra_headers=[("Set-Cookie", self._remote_cookie_header("", max_age=0))],
                )
                return

            authed, access_context = self._require_csrf()
            if not authed:
                return
            if not self._enforce_endpoint_policy("POST", path, access_context):
                return
            last_activity[0] = time.monotonic()

            if path == "/api/ui/rotate-key":
                try:
                    key_mgr.rotate_key()
                    mobile_url = ui_auth.build_mobile_bootstrap_url(
                        listen_cfg=listen_cfg,
                        bound_port=self._bound_port(),
                        key_bytes=key_mgr.get_key_bytes(),
                    )
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "rotated": True,
                            "key_source": key_mgr.key_source,
                            "mobile_url": mobile_url,
                        },
                    )
                except PermissionError as exc:
                    self._send_json(403, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/optimize/apply":
                try:
                    body = self._read_json_body()
                    res = ui_control.apply_optimize_plan(
                        action_ids=body.get("action_ids") if isinstance(body.get("action_ids"), list) else [],
                        expected_plan_hash=str(body.get("expected_plan_hash") or ""),
                        cwd=cwd,
                        state_dir=state_dir,
                        config_path=cfg_path_override,
                        allow_billing_escalation=(access_context == "local"),
                    )
                    self._send_json_ctx(200, res, access_context=access_context)
                except ui_control.OptimizePlanStaleError as exc:
                    self._send_json(409, {"ok": False, "error": "plan_stale", "message": str(exc)})
                except ui_control.OptimizeAuthorityError as exc:
                    self._send_json(403, {"ok": False, "error": str(exc)})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/optimize/rollback":
                try:
                    body = self._read_json_body()
                    strategy = str(body.get("strategy") or "fail_closed")
                    if access_context == "remote" and strategy == "force":
                        self._send_json(
                            403,
                            {
                                "ok": False,
                                "error": "remote_privilege_locked",
                                "required_context": "local",
                                "message": "Force rollback is locked to localhost (127.0.0.1).",
                            },
                        )
                        return
                    res = ui_control.rollback_optimization_from_ui(
                        tx_id=str(body.get("tx_id") or ""),
                        strategy=strategy,
                        state_dir=state_dir,
                        config_path=cfg_path_override,
                    )
                    code = int(res.get("status_code") or (200 if res.get("ok") else 400))
                    self._send_json_ctx(code, res, access_context=access_context)
                except ui_control.OptimizeAuthorityError as exc:
                    self._send_json(403, {"ok": False, "error": str(exc)})
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/optimize/ack":
                try:
                    res = ui_control.ack_auto_optimizations_from_ui(
                        state_dir=state_dir,
                        config_path=cfg_path_override,
                    )
                    self._send_json(200, res)
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/optimize/policy":
                try:
                    body = self._read_json_body()
                    mode_arg = body.get("mode")
                    if not isinstance(mode_arg, str):
                        raise ValueError("mode must be a string: notify | auto | off")
                    res = ui_control.update_optimization_policy_from_ui(
                        mode=mode_arg,
                        config_path=cfg_path_override,
                    )
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/optimize/tombstone/clear":
                try:
                    body = self._read_json_body()
                    key = str(body.get("key") or "").strip()
                    if not key:
                        raise ValueError("tombstone key is required")
                    res = ui_control.clear_suppression_tombstone_from_ui(
                        key,
                        state_dir=state_dir,
                        config_path=cfg_path_override,
                    )
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/slo/reset":
                try:
                    body = self._read_json_body()
                    tk = str(body.get("target_key") or "").strip() or None
                    sc = str(body.get("scene") or "").strip() or None
                    res = ui_control.reset_slo_window_from_ui(
                        target_key=tk,
                        scene=sc,
                        state_dir=state_dir,
                    )
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/routing/pin":
                try:
                    body = self._read_json_body()
                    res = ui_control.update_routing_pin_from_ui(
                        scene=str(body.get("scene") or ""),
                        candidate=str(body.get("candidate") or ""),
                        config_path=cfg_path_override,
                        state_dir=state_dir,
                        cwd=cwd,
                    )
                    self._send_json_ctx(200, res, access_context=access_context)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/jobs/dismiss-stale":
                try:
                    res = jobs.dismiss_stale_jobs()
                    self._send_json(200, res)
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path.startswith("/api/jobs/") and path.endswith("/dismiss"):
                job_id = urllib.parse.unquote(path[len("/api/jobs/"):-len("/dismiss")]).strip("/")
                try:
                    body = self._read_json_body()
                    reason = str(body.get("reason") or "dismissed from Web UI")
                    view = jobs.dismiss_job(job_id, reason=reason)
                    self._send_json(200, view)
                except jobs.JobError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path.startswith("/api/jobs/") and path.endswith("/cancel"):
                job_id = urllib.parse.unquote(path[len("/api/jobs/"):-len("/cancel")]).strip("/")
                try:
                    view = jobs.cancel_job(job_id)
                    self._send_json(200, view)
                except jobs.JobError as exc:
                    self._send_json(404, {"ok": False, "error": str(exc)})
                return

            if path.startswith("/api/jobs/") and path.endswith("/secret"):
                job_id = urllib.parse.unquote(path[len("/api/jobs/"):-len("/secret")]).strip("/")
                rl_ip = self._client_ip_for_rl()
                rl_ok, rl_retry = away_rate_limiter.check(rl_ip)
                if not rl_ok:
                    self._send_json(
                        429,
                        {"ok": False, "error": "rate_limited", "retry_after_sec": rl_retry},
                        extra_headers=[("Retry-After", str(max(1, int(rl_retry))))],
                    )
                    return
                if access_context == "remote" and not away_enabled:
                    away_rate_limiter.record_failure(rl_ip)
                    self._send_json(
                        403,
                        {
                            "ok": False,
                            "error": "away_mode_disabled",
                            "message": "Remote secret handoff requires Away Mode to be explicitly enabled.",
                        },
                    )
                    return
                try:
                    body = self._read_json_body(max_bytes=16384, require_json_ct=True)
                    raw_fields = body.get("fields")
                    if not isinstance(raw_fields, dict) or not raw_fields:
                        away_rate_limiter.record_failure(rl_ip)
                        self._send_json(400, {"ok": False, "error": "invalid_fields"})
                        return
                    clean_id = job_store.validate_job_id(job_id)
                    jpath = job_store.job_path(clean_id)
                    if not jpath.is_file():
                        away_rate_limiter.record_failure(rl_ip)
                        self._send_json(404, {"ok": False, "error": "job_not_found"})
                        return
                    with job_store.job_lock(jpath):
                        parent = job_store.read_job(jpath)
                        if (
                            parent.get("status") != "needs_input"
                            or parent.get("dismissed_at")
                            or parent.get("resumed_by")
                            or parent.get("checkpoint_consumed")
                        ):
                            away_rate_limiter.record_failure(rl_ip)
                            self._send_json(409, {"ok": False, "error": "job_not_resumable"})
                            return
                        ir = job_store.normalize_input_request(parent.get("input_request"))
                        if ir is None:
                            self._send_json(400, {"ok": False, "error": "missing_input_request"})
                            return
                        if ir.get("kind") not in ("secret_form", "auth_login"):
                            away_rate_limiter.record_failure(rl_ip)
                            self._send_json(400, {"ok": False, "error": "secret_form_kind_required"})
                            return
                        if job_store.is_input_request_expired(ir):
                            self._send_json(409, {"ok": False, "error": "session_expired"})
                            return
                        sfields = ir.get("secret_fields")
                        if not isinstance(sfields, list) or not sfields:
                            self._send_json(400, {"ok": False, "error": "no_secret_fields"})
                            return
                        preq = parent.get("request") if isinstance(parent.get("request"), dict) else {}
                        pinned_backend = str(preq.get("backend") or "").strip()
                        if not pinned_backend.lower().startswith("plugin:"):
                            self._send_json(400, {"ok": False, "error": "not_a_plugin_job"})
                            return
                        allowed_fields = [str(f["name"]) for f in sfields if isinstance(f, dict) and f.get("name")]
                        required_fields = [
                            str(f["name"]) for f in sfields if isinstance(f, dict) and f.get("name") and f.get("required", True)
                        ]
                        ckpt_token = str(parent.get("checkpoint_token") or "")

                        # Strictly ignore any client-supplied plugin_id/path; filter to server-pinned allowed_fields
                        clean_fields: dict[str, str] = {}
                        for k, v in raw_fields.items():
                            ks = str(k or "").strip()
                            if ks not in allowed_fields:
                                away_rate_limiter.record_failure(rl_ip)
                                self._send_json(400, {"ok": False, "error": "disallowed_field"})
                                return
                            vs = str(v if isinstance(v, str) else "").strip()
                            if vs:
                                clean_fields[ks] = vs
                        for req_k in required_fields:
                            if not clean_fields.get(req_k):
                                away_rate_limiter.record_failure(rl_ip)
                                self._send_json(400, {"ok": False, "error": f"missing_required_field:{req_k}"})
                                return
                        if not clean_fields:
                            away_rate_limiter.record_failure(rl_ip)
                            self._send_json(400, {"ok": False, "error": "empty_fields"})
                            return

                        import plugin_dispatch as _pd

                        cfg_out = _pd.configure_plugin_auth(
                            pinned_backend,
                            fields=clean_fields,
                            checkpoint_token=ckpt_token or None,
                            allowed_fields=allowed_fields,
                            config_dir=config_dir,
                            state_dir=eff_state_dir,
                        )
                        resumed_child: dict[str, Any] | None = None
                        if bool(body.get("auto_resume", True)):
                            rfn = resume_job_fn or jobs.resume_job
                            resumed_child = rfn(clean_id, user_input="", confirmed=True, caller="ui_away", is_tty=False)
                    away_rate_limiter.record_success(rl_ip)
                    last_activity[0] = time.monotonic()
                    resp_payload: dict[str, Any] = {
                        "ok": True,
                        "parent_job_id": clean_id,
                        "configured_keys": cfg_out.get("configured_keys") or list(clean_fields.keys()),
                        "resumed": resumed_child is not None,
                    }
                    if resumed_child is not None:
                        resp_payload["job_id"] = resumed_child.get("job_id")
                        resp_payload["status"] = resumed_child.get("status", "working")
                    self._send_json_ctx(200, resp_payload, access_context=access_context)
                except (ValueError, json.JSONDecodeError) as exc:
                    away_rate_limiter.record_failure(rl_ip)
                    self._send_json(
                        400,
                        {"ok": False, "error": "invalid_secret_request" if access_context == "remote" else str(exc)},
                    )
                except Exception as exc:
                    away_rate_limiter.record_failure(rl_ip)
                    msg = str(exc)
                    if "[JOB_DISMISSED]" in msg or "[CHECKPOINT_CONSUMED]" in msg or "[SESSION_EXPIRED]" in msg:
                        self._send_json_ctx(409, {"ok": False, "error": msg}, access_context=access_context)
                    else:
                        self._send_json_ctx(
                            500,
                            {"ok": False, "error": "secret_configure_failed" if access_context == "remote" else msg},
                            access_context=access_context,
                        )
                return

            if path.startswith("/api/jobs/") and path.endswith("/resume"):
                job_id = urllib.parse.unquote(path[len("/api/jobs/"):-len("/resume")]).strip("/")
                rl_ip = self._client_ip_for_rl()
                try:
                    body = self._read_json_body(max_bytes=16384)
                    clean_id = job_store.validate_job_id(job_id)
                    jpath = job_store.job_path(clean_id)
                    if not jpath.is_file():
                        self._send_json(404, {"ok": False, "error": "job_not_found"})
                        return
                    with job_store.job_lock(jpath):
                        parent = job_store.read_job(jpath)
                        if (
                            parent.get("status") != "needs_input"
                            or parent.get("dismissed_at")
                            or parent.get("resumed_by")
                            or parent.get("checkpoint_consumed")
                        ):
                            self._send_json(409, {"ok": False, "error": "job_not_resumable"})
                            return
                        ir = job_store.normalize_input_request(parent.get("input_request"))
                        if ir is None:
                            self._send_json(400, {"ok": False, "error": "missing_input_request"})
                            return
                        kind = str(ir.get("kind") or "")
                        if kind in job_store.HUMAN_APPROVAL_KINDS or kind != "clarification":
                            if (
                                away_enabled
                                and access_context == "remote"
                                and body.get("confirmed") is True
                                and kind in ("approval", "auth_login")
                            ):
                                rl_ok, rl_retry = away_rate_limiter.check(rl_ip)
                                if not rl_ok:
                                    self._send_json(
                                        429,
                                        {"ok": False, "error": "rate_limited", "retry_after_sec": rl_retry},
                                        extra_headers=[("Retry-After", str(max(1, int(rl_retry))))],
                                    )
                                    return
                                rfn = resume_job_fn or jobs.resume_job
                                child = rfn(clean_id, user_input="", confirmed=True, caller="ui_away", is_tty=False)
                                away_rate_limiter.record_success(rl_ip)
                                last_activity[0] = time.monotonic()
                                self._send_json_ctx(
                                    200,
                                    {
                                        "ok": True,
                                        "parent_job_id": clean_id,
                                        "job_id": child.get("job_id"),
                                        "status": child.get("status", "working"),
                                        "job": child,
                                    },
                                    access_context=access_context,
                                )
                                return
                            away_rate_limiter.record_failure(rl_ip)
                            self._send_json(
                                403,
                                {
                                    "ok": False,
                                    "error": "human_approval_cli_only",
                                    "message": "Human approval, auth login, and captcha checkpoints can only be resumed in an interactive terminal TTY (or authenticated Away Mode for approval/auth_login).",
                                },
                            )
                            return
                    raw_input = body.get("user_input")
                    if not isinstance(raw_input, str) or not (1 <= len(raw_input.strip()) <= 4000):
                        self._send_json(400, {"ok": False, "error": "invalid_user_input"})
                        return
                    clean_input = raw_input.strip()
                    if access_context == "remote":
                        preq = parent.get("request") if isinstance(parent.get("request"), dict) else {}
                        try:
                            sc_spec = scenes.get_scene(str(preq.get("scene") or "research"), cwd=preq.get("cwd"))
                        except Exception:
                            sc_spec = None
                        if (
                            sc_spec is None
                            or sc_spec.access != "read"
                            or sc_spec.trust == "external"
                            or bool(preq.get("allow_external"))
                            or bool(preq.get("allow_brain"))
                            or bool(preq.get("web"))
                        ):
                            self._send_json(
                                403,
                                {
                                    "ok": False,
                                    "error": "remote_privilege_locked",
                                    "required_context": "local",
                                    "message": "Remote clarification resume is restricted to read-only, non-external, non-brain jobs.",
                                },
                            )
                            return
                    rfn = resume_job_fn or jobs.resume_job
                    child = rfn(clean_id, user_input=clean_input, confirmed=False, caller="ui", is_tty=False)
                    last_activity[0] = time.monotonic()
                    self._send_json_ctx(
                        200,
                        {
                            "ok": True,
                            "parent_job_id": clean_id,
                            "job_id": child.get("job_id"),
                            "status": child.get("status", "working"),
                            "job": child,
                        },
                        access_context=access_context,
                    )
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    msg = str(exc)
                    if "[HUMAN_APPROVAL_REQUIRED]" in msg:
                        self._send_json_ctx(403, {"ok": False, "error": "human_approval_cli_only", "message": msg}, access_context=access_context)
                    elif "[JOB_DISMISSED]" in msg or "[CHECKPOINT_CONSUMED]" in msg or "[SESSION_EXPIRED]" in msg:
                        self._send_json_ctx(409, {"ok": False, "error": msg}, access_context=access_context)
                    else:
                        self._send_json_ctx(
                            500,
                            {"ok": False, "error": "resume_failed" if access_context == "remote" else msg},
                            access_context=access_context,
                        )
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
            ):
                self._send_json(
                    403,
                    {
                        "ok": False,
                        "error": "cli_only_mutation",
                        "message": "Remote plugin install and removal are disabled over localhost HTTP; run `offload.py plugin add|rm` in your terminal.",
                    },
                )
                return

            if path == "/api/plugins/check-updates":
                import plugin_registry as _pr

                try:
                    body = self._read_json_body(require_json_ct=True)
                    refresh_remote = bool(body.get("refresh", True))
                    cfg_cur = ui_control._load_config_at(cfg_path_override)
                    custom_regs = (
                        cfg_cur.get("plugin_registries")
                        if isinstance(cfg_cur, dict) and isinstance(cfg_cur.get("plugin_registries"), list)
                        else None
                    )
                    rep = _pr.check_plugin_updates(
                        config_dir=config_dir,
                        state_root=st_root,
                        refresh_remote=refresh_remote,
                        custom_registries=custom_regs,
                    )
                    self._send_json(200, {"ok": True, **rep})
                except (ValueError, json.JSONDecodeError, _pr.PluginError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/plugins/update":
                import plugin_registry as _pr

                try:
                    body = self._read_json_body(require_json_ct=True)
                    raw_pid = body.get("id")
                    pid = str(raw_pid).strip() if raw_pid else None
                    refresh_remote = bool(body.get("refresh", False))
                    cfg_cur = ui_control._load_config_at(cfg_path_override)
                    custom_regs = (
                        cfg_cur.get("plugin_registries")
                        if isinstance(cfg_cur, dict) and isinstance(cfg_cur.get("plugin_registries"), list)
                        else None
                    )
                    # Hardcoded safety invariants over HTTP: NEVER allow privilege escalation,
                    # breaking/major/auth-migration upgrades, dev plugins, or local directories.
                    res = _pr.update_plugin(
                        pid,
                        config_dir=config_dir,
                        state_root=st_root,
                        approve_escalation=False,
                        allow_breaking=False,
                        refresh_remote=refresh_remote,
                        skip_dev=True,
                        skip_local_dir=True,
                        custom_registries=custom_regs,
                    )
                    post_update_auth: list[dict[str, Any]] = []
                    for upgraded in res.get("updated") or []:
                        if not isinstance(upgraded, dict):
                            continue
                        upid = str(upgraded.get("id") or "")
                        if upgraded.get("transport_type") != "stdio-rpc" or not upid:
                            continue
                        try:
                            import plugin_rpc as _prpc

                            pdir = _pr.plugins_dir(config_dir) / _pr.encode_plugin_id(upid)
                            mf = json.loads((pdir / "ao-plugin.json").read_text(encoding="utf-8"))
                            cmd = (mf.get("transport") or {}).get("command") or []
                            if isinstance(cmd, list) and cmd:
                                outcome = _prpc.invoke_plugin_rpc(
                                    plugin_id=upid,
                                    plugin_root=pdir,
                                    expected_tree_sha256=str(upgraded.get("tree_sha256") or ""),
                                    command=[str(c) for c in cmd],
                                    plugin_data_dir=_pr.plugin_data_dir(upid, state_root=st_root),
                                    method="plugin/handshake",
                                    handshake_timeout_sec=3.0,
                                    total_timeout_sec=4.0,
                                    record_breaker=False,
                                )
                                auth_st = str((outcome.result or {}).get("auth_status") or "")
                                if auth_st == "needs_login":
                                    post_update_auth.append({
                                        "id": upid,
                                        "auth_status": "needs_login",
                                        "detail": str((outcome.result or {}).get("auth_hint") or ""),
                                    })
                        except Exception:
                            pass
                    payload = {**res, "post_update_auth": post_update_auth}
                    if pid and not res.get("updated") and (
                        res.get("escalations_blocked") or res.get("breaking_blocked")
                    ):
                        payload["ok"] = False
                        payload["error"] = "cli_review_required"
                        self._send_json(409, payload)
                    else:
                        self._send_json(200, payload)
                except (_pr.PluginTamperedError, _pr.PluginYankedError) as exc:
                    self._send_json(403, {"ok": False, "error": str(exc)})
                except (ValueError, json.JSONDecodeError, _pr.PluginError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/plugins/pin":
                import plugin_registry as _pr

                try:
                    body = self._read_json_body(require_json_ct=True)
                    pid = str(body.get("id") or "").strip()
                    if not pid:
                        raise ValueError("id is required")
                    pinned = bool(body.get("pinned", True))
                    res = _pr.pin_plugin(pid, pinned=pinned, config_dir=config_dir)
                    self._send_json(200, {"ok": True, **res})
                except (ValueError, json.JSONDecodeError, _pr.PluginError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/plugins/rollback":
                import plugin_registry as _pr

                try:
                    body = self._read_json_body(require_json_ct=True)
                    pid = str(body.get("id") or "").strip()
                    if not pid:
                        raise ValueError("id is required")
                    res = _pr.rollback_plugin(pid, config_dir=config_dir, state_root=st_root)
                    self._send_json(200, res)
                except (_pr.PluginTamperedError, _pr.PluginYankedError) as exc:
                    self._send_json(403, {"ok": False, "error": str(exc)})
                except (ValueError, json.JSONDecodeError, _pr.PluginError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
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

            if path in ("/api/fingerprint/run", "/api/fingerprint/baseline"):
                import diagnostic_runner as _dr

                try:
                    body = self._read_json_body()
                    target = str(body.get("target") or "").strip()
                    if not target:
                        raise ValueError("Missing required field: target")
                    is_baseline = path == "/api/fingerprint/baseline" or bool(body.get("pin_baseline", False))
                    mode = str(body.get("mode") or ("baseline" if is_baseline else "quick")).strip().lower()
                    res = _dr.run_fingerprint_probe(
                        target,
                        mode=mode,
                        pin_baseline=is_baseline,
                        user_config=backends.load_user_config(),
                        config_dir=config_dir,
                        state_dir=sdir,
                    )
                    self._send_json(200, res)
                except (_dr.DiagnosticError, ValueError, json.JSONDecodeError) as exc:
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
                        clear_snooze=bool(clear_snooze or mode_arg == "auto"),
                        config_path=cfg_path_override or backends.user_config_path(),
                    )
                    cfg_after = ui_control._load_config_at(cfg_path_override)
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

            if path == "/api/update/snooze":
                try:
                    cfg_cur = ui_control._load_config_at(cfg_path_override)
                    cur_mode = update_check.resolve_update_mode(config=cfg_cur)
                    if access_context == "remote" and cur_mode == "auto":
                        self._send_json(
                            403,
                            {
                                "ok": False,
                                "error": "remote_privilege_locked",
                                "required_context": "local",
                                "message": "Snoozing updates while auto-upgrade mode is active is locked to localhost (127.0.0.1).",
                            },
                        )
                        return
                    body = self._read_json_body()
                    clear_flag = bool(body.get("clear", False))
                    raw_ver = str(body.get("version") or "").strip()
                    if not clear_flag:
                        norm_v = update_check.normalize_semver(raw_ver)
                        if not norm_v:
                            raise ValueError("Provide a valid SemVer version (e.g. '3.0.1') or clear=true")
                        pref_res = update_check.update_config_prefs(
                            snooze_version=norm_v,
                            config_path=cfg_path_override or backends.user_config_path(),
                        )
                    else:
                        pref_res = update_check.update_config_prefs(
                            clear_snooze=True,
                            config_path=cfg_path_override or backends.user_config_path(),
                        )
                    cfg_after = ui_control._load_config_at(cfg_path_override)
                    st_after = update_check.check_update_status(
                        running_version=RUNNING_VERSION,
                        launch_root=LAUNCH_ROOT,
                        state_dir=state_dir,
                        config=cfg_after,
                        trigger_async=None,
                        consume_notice=False,
                    )
                    last_activity[0] = time.monotonic()
                    self._send_json_ctx(
                        200,
                        {"ok": True, "update_check": pref_res["update_check"], "update": st_after},
                        access_context=access_context,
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

            if path == "/api/peers/probe":
                import peer_offload as _po

                try:
                    body = self._read_json_body()
                    pid = str(body.get("peer_id") or "").strip()
                    res = _po.probe_remote_peer(
                        pid,
                        user_config=ui_control._load_config_at(cfg_path_override),
                        timeout=4.0,
                    )
                    last_activity[0] = time.monotonic()
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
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

            if path == "/api/backends/config":
                try:
                    body = self._read_json_body()
                    bname = str(body.get("backend") or "")
                    res = ui_workbench.update_backend_config_from_ui(
                        bname,
                        body.get("config") if isinstance(body.get("config"), dict) else body,
                        config_path=cfg_path_override,
                    )
                    last_activity[0] = time.monotonic()
                    self._send_json(200, res)
                except PermissionError as exc:
                    self._send_json(403, {"ok": False, "error": str(exc)})
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/policy/update":
                try:
                    body = self._read_json_body()
                    res = ui_workbench.update_guard_policy_from_ui(
                        body,
                        policy_path=policy_path_override,
                    )
                    last_activity[0] = time.monotonic()
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/policy/clear":
                try:
                    body = self._read_json_body()
                    res = ui_workbench.clear_guard_policy_from_ui(
                        str(body.get("workspace_path") or ""),
                        policy_path=policy_path_override,
                    )
                    last_activity[0] = time.monotonic()
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/guardrails/config":
                try:
                    body = self._read_json_body()
                    res = ui_workbench.update_guardrails_config_from_ui(
                        body,
                        config_path=cfg_path_override,
                    )
                    last_activity[0] = time.monotonic()
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/playground/run":
                if not playground_sem.acquire(blocking=False):
                    self._send_json(429, {"ok": False, "error": "playground_busy"})
                    return
                try:
                    body = self._read_json_body(max_bytes=16384)
                    resolved_targets, clean_prompt = ui_workbench.validate_playground_request(
                        body.get("targets"),
                        body.get("prompt"),
                        access_context=access_context,
                        config_path=cfg_path_override,
                    )
                    cfg_pg = ui_control._load_config_at(cfg_path_override)
                    b_path_pg = budget.resolve_budget_path(eff_state_dir)
                    b_res = budget.reserve_budget(
                        cfg_pg,
                        cwd=cwd or os.getcwd(),
                        budget_path=b_path_pg,
                        ttl_sec=60.0,
                    )
                    if not b_res.get("allowed", True):
                        self._send_json(
                            403,
                            {
                                "ok": False,
                                "error": "budget_exceeded",
                                "message": str(b_res.get("hard_block_reason") or "Budget cap reached"),
                            },
                        )
                        return
                    res_id = b_res.get("reservation_id")
                    try:
                        import runner as _runner

                        run_fn = playground_runner_fn or _runner.run_offload

                        def _exec_one(t_info: dict[str, Any], tmp_cwd: str) -> dict[str, Any]:
                            t0 = time.monotonic()
                            try:
                                r = run_fn(
                                    clean_prompt,
                                    scene="fast",
                                    cwd=tmp_cwd,
                                    backend=t_info["backend"],
                                    model=t_info["model"],
                                    thinking="off",
                                    allow_brain=False,
                                    allow_default_model=False,
                                    max_chars=2000,
                                    timeout=20,
                                    web=False,
                                    allow_external=False,
                                    _route_group_def=t_info.get("route_group_def"),
                                )
                                return {
                                    "target": t_info["target"],
                                    "backend": t_info["backend"],
                                    "model": getattr(r, "model", t_info["model"]),
                                    "billing": t_info["billing"],
                                    "ok": bool(getattr(r, "ok", False)),
                                    "latency_ms": int(getattr(r, "duration_ms", 0) or round((time.monotonic() - t0) * 1000)),
                                    "tokens_in": int(getattr(r, "input_tokens", 0) or 0),
                                    "tokens_out": int(getattr(r, "output_tokens", 0) or 0),
                                    "cost_usd": float(getattr(r, "cost_usd", 0.0) or 0.0),
                                    "output_preview": str(getattr(r, "text", "") or "")[:2000],
                                    "error": str(getattr(r, "error", "") or ""),
                                }
                            except Exception as exc_one:
                                return {
                                    "target": t_info["target"],
                                    "backend": t_info["backend"],
                                    "model": t_info["model"],
                                    "billing": t_info["billing"],
                                    "ok": False,
                                    "latency_ms": round((time.monotonic() - t0) * 1000),
                                    "tokens_in": 0,
                                    "tokens_out": 0,
                                    "cost_usd": 0.0,
                                    "output_preview": "",
                                    "error": str(exc_one),
                                }

                        with tempfile.TemporaryDirectory(prefix="ao-playground-") as empty_dir:
                            with ThreadPoolExecutor(max_workers=len(resolved_targets)) as pool:
                                futs = [pool.submit(_exec_one, ti, empty_dir) for ti in resolved_targets]
                                results = [f.result(timeout=25) for f in futs]
                    finally:
                        if res_id:
                            budget.release_budget_reservation(res_id, budget_path=b_path_pg)
                    last_activity[0] = time.monotonic()
                    self._send_json_ctx(200, {"ok": True, "results": results}, access_context=access_context)
                except PermissionError as exc:
                    self._send_json(403, {"ok": False, "error": "remote_privilege_locked", "message": str(exc)})
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                finally:
                    playground_sem.release()
                return

            if path == "/api/sessions/policy":
                try:
                    import session_hygiene as _sh

                    body = self._read_json_body()
                    cleaned, errs = _sh.validate_hygiene_patch(body)
                    if errs:
                        self._send_json(400, {"ok": False, "error": "; ".join(errs)})
                        return
                    cfg_p = cfg_path_override or backends.user_config_path()
                    ucfg = backends.load_user_config() if cfg_path_override is None else (
                        json.loads(cfg_p.read_text(encoding="utf-8")) if cfg_p.exists() else {}
                    )
                    cur = _sh.get_hygiene_config(ucfg)
                    cur.update(cleaned)
                    ucfg["session_hygiene"] = cur
                    if cfg_path_override is None:
                        backends.save_user_config(ucfg)
                    else:
                        cfg_p.parent.mkdir(parents=True, exist_ok=True)
                        cfg_p.write_text(json.dumps(ucfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    self._send_json(200, {"ok": True, "config": cur})
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/sessions/pin":
                try:
                    import session_hygiene as _sh

                    body = self._read_json_body()
                    skey = str(body.get("session_key") or "").strip()
                    pinned = bool(body.get("pinned", True))
                    if not skey:
                        self._send_json(400, {"ok": False, "error": "missing session_key"})
                        return
                    res = _sh.set_session_pinned(skey, pinned, state_root=eff_state_dir)
                    self._send_json(200 if res.get("ok") else 404, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/sessions/clean":
                try:
                    import session_hygiene as _sh

                    body = self._read_json_body()
                    skey = str(body.get("session_key") or "").strip()
                    if not skey:
                        self._send_json(400, {"ok": False, "error": "missing session_key"})
                        return
                    ucfg = backends.load_user_config()
                    confirm_ov = bool(body.get("confirm_override", False))
                    res = _sh.backup_and_cleanup_session(
                        skey,
                        user_config=ucfg,
                        force=confirm_ov,
                        state_root=eff_state_dir,
                    )
                    status_code = 200 if (res.get("ok") or res.get("skipped")) else 400
                    self._send_json(status_code, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/sessions/restore":
                try:
                    import session_hygiene as _sh

                    body = self._read_json_body()
                    skey = str(body.get("session_key") or "").strip()
                    if not skey:
                        self._send_json(400, {"ok": False, "error": "missing session_key"})
                        return
                    res = _sh.restore_session_backup(skey, state_root=eff_state_dir)
                    self._send_json(200 if res.get("ok") else 400, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/sessions/delete-backup":
                try:
                    import session_hygiene as _sh

                    body = self._read_json_body()
                    skey = str(body.get("session_key") or "").strip()
                    if not skey:
                        self._send_json(400, {"ok": False, "error": "missing session_key"})
                        return
                    res = _sh.delete_backup_now(skey, state_root=eff_state_dir)
                    self._send_json(200 if res.get("ok") else 404, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/sessions/prune":
                try:
                    import session_hygiene as _sh

                    body = self._read_json_body()
                    ucfg = backends.load_user_config()
                    skeys = body.get("session_keys")
                    if skeys is not None and not isinstance(skeys, list):
                        self._send_json(400, {"ok": False, "error": "session_keys must be a list"})
                        return
                    res = _sh.prune_sessions(
                        apply=bool(body.get("apply", False)),
                        include_unmanaged=bool(body.get("include_unmanaged", False)),
                        only_unmanaged=bool(body.get("only_unmanaged", False)),
                        only_dead_worktrees=bool(body.get("only_dead_worktrees", False)),
                        backend=(str(body.get("backend") or "").strip() or None),
                        session_keys=[str(x) for x in skeys] if skeys else None,
                        user_config=ucfg,
                        state_root=eff_state_dir,
                    )
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/storage/cleanup":
                try:
                    import ui_polish as _up

                    body = self._read_json_body()
                    days_raw = body.get("older_than_days", 7)
                    dry_raw = bool(body.get("dry_run", False))
                    res = _up.cleanup_storage(
                        state_dir=eff_state_dir,
                        log_dir=log_dir,
                        older_than_days=days_raw,
                        dry_run=dry_raw,
                    )
                    self._send_json(200, res)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/config/restore-backup":
                try:
                    import ui_polish as _up

                    body = self._read_json_body()
                    bname = str(body.get("backup_name") or "").strip()
                    res = _up.restore_config_backup(
                        bname,
                        config_path=cfg_path_override,
                        state_dir=eff_state_dir,
                    )
                    self._send_json(200, res)
                except PermissionError as exc:
                    self._send_json(403, {"ok": False, "error": "cli_only_mutation", "message": str(exc)})
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            self._send_json(404, {"ok": False, "error": "not_found"})

    server = http.server.ThreadingHTTPServer((eff_host, int(port)), DashboardHandler)
    if tls_ctx is not None:
        server.socket = tls_ctx.wrap_socket(server.socket, server_side=True)
    server._ao_last_activity = last_activity  # type: ignore[attr-defined]
    server._ao_listen_cfg = listen_cfg  # type: ignore[attr-defined]
    server._ao_tls_cert_sha256 = tls_cert_sha256  # type: ignore[attr-defined]
    server._ao_key_mgr = key_mgr  # type: ignore[attr-defined]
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
    lan: bool = False,
    tls_cert: str | None = None,
    tls_key: str | None = None,
    public_url: str | None = None,
    trust_proxy: bool = False,
    allow_hosts: tuple[str, ...] = (),
) -> int:
    """Launch the dashboard server until Ctrl+C, /api/ui/stop, or idle timeout."""
    srv_kw: dict[str, Any] = {
        "host": host,
        "port": port,
        "cwd": cwd,
        "lan": lan,
        "tls_cert": tls_cert,
        "tls_key": tls_key,
        "public_url": public_url,
        "trust_proxy": trust_proxy,
        "allow_hosts": allow_hosts,
    }
    if write_daemon_state:
        srv_kw["csrf_token"] = _get_or_create_persistent_token(state_dir)
    if state_dir is not None:
        srv_kw["state_dir"] = state_dir
    if config_dir is not None:
        srv_kw["config_dir"] = config_dir
    server, token = create_dashboard_server(**srv_kw)
    raw_lcfg = getattr(server, "_ao_listen_cfg", None)
    listen_cfg = raw_lcfg if isinstance(raw_lcfg, dict) else {}
    raw_sha = getattr(server, "_ao_tls_cert_sha256", None)
    tls_sha = raw_sha if isinstance(raw_sha, str) else ""
    raw_km = getattr(server, "_ao_key_mgr", None)
    key_mgr = raw_km if isinstance(raw_km, ui_auth.WebKeyManager) else None
    bound_host, bound_port = server.server_address[:2]
    probe_host = _local_probe_host(str(bound_host))
    display_host = f"[{probe_host}]" if ":" in probe_host else probe_host
    scheme = "https" if listen_cfg.get("tls") else "http"
    url = f"{scheme}://{display_host}:{bound_port}/?token={token}"
    if write_daemon_state:
        _write_daemon_state(
            state_dir,
            pid=os.getpid(),
            host=str(bound_host),
            port=int(bound_port),
            token=token,
            lan=bool(listen_cfg.get("lan")),
            tls=bool(listen_cfg.get("tls")),
            tls_cert_sha256=tls_sha,
            public_url=listen_cfg.get("public_url"),
            trust_proxy=bool(listen_cfg.get("trust_proxy")),
            allow_hosts=tuple(listen_cfg.get("allow_hosts") or ()),
        )
    print(f"agent-offload local dashboard running at {url} (Ctrl+C to stop)", flush=True)
    if key_mgr is not None and (listen_cfg.get("lan") or listen_cfg.get("public_info")):
        mob = ui_auth.build_mobile_bootstrap_url(
            listen_cfg=listen_cfg, bound_port=int(bound_port), key_bytes=key_mgr.get_key_bytes()
        )
        if mob:
            print(f"Mobile bootstrap link (valid 5 min): {mob}", flush=True)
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
