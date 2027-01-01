#!/usr/bin/env python3
"""Bidirectional Remote CLI Peer Offload (L1 Stateless MVP + L2 Opt-In Patch, #317).

Strict leaf module (`LEAF_MODULES` compliant: imports ONLY stdlib + `api_client`,
`backends`, `catalog`, `platform_io`, `ui_auth`). Never imports `runner`, `jobs`,
`council`, `mcp_server`, `ui`, or `offload` — `serve_peer_node()` accepts an
injected `run_offload_fn` from `offload.py`.

Zero exported accounts, cookies, or provider credentials: each peer executes
locally with its own CLIs and returns only distilled text (L1) or a strictly
validated scoped unified diff patch (L2).
"""

from __future__ import annotations

import hashlib
import http.client
import http.server
import ipaddress
import json
import os
import pathlib
import re
import secrets
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Callable

import api_client
import backends
import catalog
import platform_io
import ui_auth

PEER_PROTOCOL_VERSION = "1"
DEFAULT_PEER_PORT = 8766
DEFAULT_ALLOWED_SCENES: tuple[str, ...] = (
    "fast",
    "research",
    "review-diff",
    "check-plan",
    "independent-plan",
)
ALWAYS_BLOCKED_SCENES: frozenset[str] = frozenset({"fact-check"})
L2_SANDBOXED_BACKENDS: frozenset[str] = frozenset({"codex", "pi"})

MAX_REQUEST_BYTES = 512 * 1024  # 512 KiB
MAX_CONTEXT_FILES = 24
MAX_CONTEXT_TOTAL_BYTES = 256 * 1024  # 256 KiB
MAX_PATCH_DIFF_BYTES = 128 * 1024  # 128 KiB
MAX_PEER_TIMEOUT_SEC = 120
MAX_PEER_OUTPUT_CHARS = 16000
MAX_SERVER_CONCURRENCY = 4

_PEER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_ENV_VAR_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
_DUMMY_SHA256 = "0" * 64

_SCRUB_ENV_PREFIXES = ("AO_PEER_", "AGENT_OFFLOAD_WEB_")
_SCRUB_ENV_EXACT = frozenset({"AGENT_OFFLOAD_WEB_KEY", "AGENT_OFFLOAD_WEB_URL"})
_PEER_EXEC_CTX = threading.local()


class PeerOffloadError(RuntimeError):
    """Policy, auth, transport, or protocol error in peer offload."""

    def __init__(self, message: str, *, config_error: bool = False, timed_out: bool = False, status_code: int = 0) -> None:
        super().__init__(message)
        self.config_error = config_error
        self.timed_out = timed_out
        self.status_code = status_code


def validate_peer_id(raw: Any) -> str:
    pid = str(raw or "").strip().lower()
    if not _PEER_ID_RE.match(pid):
        raise ValueError(f"Invalid peer_id {raw!r}: must match ^[a-z0-9][a-z0-9_-]{{0,31}}$")
    return pid


def sha256_hex(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return bool(ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast)


def validate_peer_url(raw_url: str, *, allow_insecure_http: bool = False) -> dict[str, Any]:
    """Validate remote peer endpoint URL (blocks SSRF link-local/userinfo/query & cleartext non-loopback)."""
    text = str(raw_url or "").strip().rstrip("/")
    if not text:
        raise ValueError("Peer url is required")
    p = urllib.parse.urlsplit(text)
    scheme = (p.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError("Peer url must use https:// (or http:// on loopback / allow_insecure_http)")
    if p.username or p.password:
        raise ValueError("Peer url must not contain embedded credentials")
    if p.query or p.fragment:
        raise ValueError("Peer url must not contain query or fragment")
    host = (p.hostname or "").strip().lower()
    if not host or host in ("0.0.0.0", "::"):
        raise ValueError(f"Invalid peer url host: {host!r}")
    port = p.port or (443 if scheme == "https" else 80)
    if not (1 <= port <= 65535):
        raise ValueError(f"Invalid peer url port: {port}")

    is_loopback = host in ("127.0.0.1", "localhost", "::1") or ui_auth.is_loopback_ip(host)
    try:
        ip_obj = ipaddress.ip_address(host.split("%", 1)[0])
        if _is_blocked_ip(ip_obj):
            raise ValueError(f"Blocked link-local/unspecified/multicast peer IP: {host}")
    except ValueError as exc:
        if "Blocked link-local" in str(exc):
            raise
        # Hostname — resolve best-effort to block obvious cloud metadata / link-local literals
        if host in ("metadata.google.internal", "instance-data"):
            raise ValueError(f"Blocked metadata hostname: {host}")

    if scheme == "http" and not is_loopback and not allow_insecure_http:
        raise ValueError(
            f"Refusing cleartext http:// for non-loopback peer {host!r}; use https:// or set allow_insecure_http: true"
        )
    host_disp = f"[{host}]" if ":" in host else host
    default_p = 443 if scheme == "https" else 80
    netloc = host_disp if port == default_p else f"{host_disp}:{port}"
    return {
        "url": f"{scheme}://{netloc}",
        "scheme": scheme,
        "host": host,
        "port": port,
        "is_https": scheme == "https",
        "is_loopback": is_loopback,
    }


def get_remote_peers(user_config: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Read validated `config.peers.remotes` map (enforces env-only secrets; raw `token` rejected)."""
    cfg = user_config if isinstance(user_config, dict) else backends.load_user_config()
    peers_sec = cfg.get("peers") if isinstance(cfg.get("peers"), dict) else {}
    remotes_raw = peers_sec.get("remotes") if isinstance(peers_sec.get("remotes"), dict) else {}
    out: dict[str, dict[str, Any]] = {}
    for raw_id, rdef in remotes_raw.items():
        if not isinstance(rdef, dict):
            continue
        try:
            pid = validate_peer_id(raw_id)
        except ValueError:
            continue
        if rdef.get("token"):
            # Fail-closed: never accept raw plaintext peer token in config.json
            continue
        token_env = str(rdef.get("token_env") or "").strip()
        if token_env and not _ENV_VAR_RE.match(token_env):
            continue
        allow_insec = bool(rdef.get("allow_insecure_http", False))
        try:
            url_info = validate_peer_url(str(rdef.get("url") or ""), allow_insecure_http=allow_insec)
        except ValueError:
            continue
        tls_pin = str(rdef.get("tls_cert_sha256") or "").strip().lower()
        if tls_pin and not _SHA256_RE.match(tls_pin):
            continue
        scenes_raw = rdef.get("allowed_scenes")
        allowed_sc = (
            tuple(str(s).strip().lower() for s in scenes_raw if str(s).strip() and str(s).strip().lower() not in ALWAYS_BLOCKED_SCENES)
            if isinstance(scenes_raw, list) and scenes_raw
            else DEFAULT_ALLOWED_SCENES
        )
        out[pid] = {
            "id": pid,
            "url": url_info["url"],
            "host": url_info["host"],
            "port": url_info["port"],
            "is_https": url_info["is_https"],
            "peer_id": str(rdef.get("peer_id") or socket.gethostname() or "client").strip().lower()[:32],
            "token_env": token_env,
            "tls_cert_sha256": tls_pin,
            "allow_insecure_http": allow_insec,
            "default_model": str(rdef.get("default_model") or "").strip(),
            "capability_band": str(rdef.get("capability_band") or "read").strip().lower(),
            "billing": catalog.normalize_billing_mode(str(rdef.get("billing") or "subscription")),
            "allowed_scenes": allowed_sc,
            "allow_l2_patch": bool(rdef.get("allow_l2_patch", False)),
        }
    return out


def remote_peers_configured(user_config: dict[str, Any] | None = None) -> bool:
    return bool(get_remote_peers(user_config))


def _is_safe_rel_path(raw_path: str) -> tuple[bool, str]:
    p = str(raw_path or "").strip().replace("\\", "/")
    if not p or p.startswith("/") or "\x00" in p or "\n" in p or "\r" in p:
        return False, ""
    if re.match(r"^[A-Za-z]:", p):
        return False, ""
    parts = [seg for seg in p.split("/") if seg]
    if not parts or any(seg in (".", "..", ".git") for seg in parts):
        return False, ""
    clean = "/".join(parts)
    if api_client.is_sensitive_path(clean):
        return False, ""
    return True, clean


def pack_context_files(cwd: str, files: list[str] | None) -> tuple[dict[str, str], list[str]]:
    """Read bounded, non-sensitive, non-symlink relative UTF-8 files for L1/L2 peer transport."""
    if not files:
        return {}, []
    root = pathlib.Path(cwd).resolve()
    packed: dict[str, str] = {}
    warnings: list[str] = []
    total_bytes = 0
    for raw in files:
        if len(packed) >= MAX_CONTEXT_FILES:
            warnings.append(f"peer context_files capped at {MAX_CONTEXT_FILES} files")
            break
        ok, rel = _is_safe_rel_path(raw)
        if not ok:
            warnings.append(f"skipped unsafe/sensitive file for peer transport: {raw}")
            continue
        target = root / rel
        try:
            st = os.lstat(target)
        except OSError:
            warnings.append(f"missing file for peer transport: {rel}")
            continue
        import stat as _stat

        if _stat.S_ISLNK(st.st_mode) or not _stat.S_ISREG(st.st_mode):
            warnings.append(f"skipped symlink/non-regular file for peer transport: {rel}")
            continue
        try:
            resolved = target.resolve()
            resolved.relative_to(root)
        except (OSError, ValueError):
            warnings.append(f"skipped out-of-workspace file: {rel}")
            continue
        raw_b = resolved.read_bytes()
        if b"\x00" in raw_b:
            warnings.append(f"skipped binary file for peer transport: {rel}")
            continue
        if total_bytes + len(raw_b) > MAX_CONTEXT_TOTAL_BYTES:
            warnings.append(f"peer context_files total size cap ({MAX_CONTEXT_TOTAL_BYTES}B) reached; skipped {rel}")
            continue
        packed[rel] = raw_b.decode("utf-8", errors="replace")
        total_bytes += len(raw_b)
    return packed, warnings


def validate_l2_patch_diff(patch_diff: str, owned_files: list[str]) -> tuple[bool, str]:
    """Fail-closed validation of L2 unified diff (blocks symlinks, renames, binary, out-of-scope paths)."""
    raw = str(patch_diff or "")
    if not raw.strip():
        return True, ""
    if len(raw.encode("utf-8")) > MAX_PATCH_DIFF_BYTES:
        return False, "patch_diff_too_large"
    allowed: set[str] = set()
    for f in owned_files:
        ok, rel = _is_safe_rel_path(f)
        if ok:
            allowed.add(rel)
    if not allowed:
        return False, "empty_owned_files"

    for line in raw.splitlines():
        if line.startswith(("new file mode 120000", "old mode 120000", "new mode 120000")):
            return False, "symlink_mode_forbidden"
        if line.startswith(("rename from ", "rename to ", "copy from ", "copy to ", "GIT binary patch", "Binary files ")):
            return False, f"unsafe_patch_directive:{line[:32]}"
        if line.startswith("diff --git "):
            parts = line.split()
            if len(parts) < 4:
                return False, "malformed_diff_header"
            for tok in (parts[2], parts[3]):
                rel_p = tok[2:] if tok.startswith(("a/", "b/")) else tok
                ok, clean = _is_safe_rel_path(rel_p)
                if not ok or clean not in allowed:
                    return False, f"patch_path_out_of_scope:{rel_p}"
        elif line.startswith(("+++ ", "--- ")):
            tok = line[4:].split("\t", 1)[0].strip()
            if tok == "/dev/null":
                continue
            rel_p = tok[2:] if tok.startswith(("a/", "b/")) else tok
            ok, clean = _is_safe_rel_path(rel_p)
            if not ok or clean not in allowed:
                return False, f"patch_header_out_of_scope:{rel_p}"
    return True, ""


def _peer_http_json(
    method: str,
    path: str,
    *,
    peer_cfg: dict[str, Any],
    token: str,
    body_obj: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> tuple[int, dict[str, Any]]:
    """Direct stdlib HTTP/HTTPS request with TLS cert-pin check BEFORE sending headers & zero redirects."""
    host = str(peer_cfg["host"])
    port = int(peer_cfg["port"])
    is_https = bool(peer_cfg["is_https"])
    tls_pin = str(peer_cfg.get("tls_cert_sha256") or "").strip().lower()

    conn: http.client.HTTPConnection | None = None
    try:
        if is_https:
            if tls_pin:
                ctx = ui_auth.build_local_probe_ssl_context()
                conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ctx)
            else:
                ctx = ssl.create_default_context()
                ctx.minimum_version = ssl.TLSVersion.TLSv1_2
                conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ctx)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)

        # Connect FIRST, verify resolved peer IP (anti-DNS-rebinding SSRF) and TLS pin BEFORE sending headers!
        conn.connect()
        if conn.sock is not None:
            peer_ip_s = str(conn.sock.getpeername()[0]).split("%", 1)[0]
            try:
                peer_ip_obj = ipaddress.ip_address(peer_ip_s)
                if _is_blocked_ip(peer_ip_obj):
                    raise PeerOffloadError(
                        f"Blocked resolved peer IP (link-local/unspecified/multicast): {peer_ip_s}",
                        config_error=True,
                    )
            except ValueError:
                pass
            if is_https and tls_pin:
                peer_der = conn.sock.getpeercert(binary_form=True)
                actual_sha = ui_auth.compute_der_sha256(peer_der)
                if not actual_sha or not secrets.compare_digest(actual_sha.lower(), tls_pin):
                    raise PeerOffloadError(
                        f"TLS certificate pin mismatch for peer {peer_cfg['id']!r}",
                        config_error=True,
                    )

        headers: dict[str, str] = {
            "Authorization": f"Bearer {token}",
            "X-AO-Peer-Id": str(peer_cfg.get("peer_id") or "client"),
            "X-AO-Peer-Hop": "1",
            "Accept": "application/json",
        }
        raw_body: bytes | None = None
        if body_obj is not None:
            raw_body = json.dumps(body_obj, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(raw_body))

        conn.request(method, path, body=raw_body, headers=headers)
        resp = conn.getresponse()
        # Explicitly never follow 30x redirects (prevents Authorization leak)
        if 300 <= resp.status < 400:
            raise PeerOffloadError(f"Peer {peer_cfg['id']!r} returned unexpected redirect HTTP {resp.status}", config_error=True)
        raw = resp.read(MAX_REQUEST_BYTES + 4096).decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else {}
        except ValueError:
            parsed = {"ok": False, "error": f"non_json_response_http_{resp.status}"}
        return int(resp.status), parsed if isinstance(parsed, dict) else {"ok": False, "error": "invalid_json"}
    except PeerOffloadError:
        raise
    except (socket.timeout, TimeoutError) as exc:
        raise PeerOffloadError(f"Peer {peer_cfg['id']!r} timed out after {timeout}s: {exc}", timed_out=True) from exc
    except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
        raise PeerOffloadError(f"Peer {peer_cfg['id']!r} connection error: {exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def probe_remote_peer(
    peer_id: str,
    *,
    user_config: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
    timeout: float = 4.0,
) -> dict[str, Any]:
    """Probe a configured remote peer's `/peer/v1/health` endpoint (local-only from Web UI)."""
    env_map = env if env is not None else os.environ
    peers = get_remote_peers(user_config)
    pid = validate_peer_id(peer_id)
    pcfg = peers.get(pid)
    if not pcfg:
        raise ValueError(f"Unknown remote peer: {pid!r}")
    token_env = pcfg.get("token_env") or ""
    token = str(env_map.get(token_env) or "").strip() if token_env else ""
    if not token:
        return {"ok": False, "peer_id": pid, "error": f"missing_token_env:{token_env or 'unset'}"}
    t0 = time.monotonic()
    try:
        status, data = _peer_http_json("GET", "/peer/v1/health", peer_cfg=pcfg, token=token, timeout=timeout)
        dur = round((time.monotonic() - t0) * 1000)
        if status == 200 and data.get("ok"):
            return {"ok": True, "peer_id": pid, "latency_ms": dur, "health": data}
        return {"ok": False, "peer_id": pid, "latency_ms": dur, "status": status, "error": str(data.get("error") or f"http_{status}")}
    except PeerOffloadError as exc:
        return {"ok": False, "peer_id": pid, "latency_ms": round((time.monotonic() - t0) * 1000), "error": str(exc)}


def dispatch_remote_peer(
    *,
    backend: str | None,
    resolved_model: str | None,
    scene: str,
    access: str,
    prompt: str,
    cwd: str,
    files: list[str] | None,
    max_chars: int,
    timeout: int,
    user_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse `peer:<id>` / `remote` target args and delegate to `call_remote_peer`."""
    raw_b = str(backend or "")
    pid = raw_b[5:].strip() if raw_b.lower().startswith("peer:") else ""
    pm = str(resolved_model or "")
    if not pid and "/" in pm:
        pid, _, pm = pm.partition("/")
    elif not pid:
        pid, pm = (pm or next(iter(get_remote_peers(user_config)), "")), ""
    return call_remote_peer(
        peer_id=pid,
        scene=scene,
        access=access,
        prompt=prompt,
        model=pm,
        cwd=cwd,
        files=files,
        max_chars=max_chars,
        timeout=timeout,
        user_config=user_config,
    )


def call_remote_peer(
    *,
    peer_id: str,
    scene: str,
    access: str,
    prompt: str,
    model: str = "",
    cwd: str,
    files: list[str] | None = None,
    max_chars: int = 8000,
    timeout: int = 90,
    user_config: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Invoke a configured remote peer and return an `api_res`-compatible dict for `runner.py`."""
    if getattr(_PEER_EXEC_CTX, "in_peer_server", False):
        raise PeerOffloadError("peer_hop_loop_blocked: outbound remote peer calls are forbidden inside `offload.py serve`", config_error=True)
    env_map = env if env is not None else os.environ
    peers = get_remote_peers(user_config)
    pid = validate_peer_id(peer_id)
    pcfg = peers.get(pid)
    if not pcfg:
        return {"ok": False, "config_error": f"Unknown remote peer '{pid}' in config.peers.remotes", "parsed": {}}
    token_env = pcfg.get("token_env") or ""
    token = str(env_map.get(token_env) or "").strip() if token_env else ""
    if not token:
        return {"ok": False, "config_error": f"Peer token env var '{token_env}' is not set", "parsed": {}}

    sc = str(scene or "research").strip().lower()
    if sc in ALWAYS_BLOCKED_SCENES:
        raise PeerOffloadError(f"Scene {sc!r} is forbidden over remote peer offload", config_error=True)
    mode = "l2_patch" if access == "write" else "l1_stateless"
    if mode == "l2_patch" and not pcfg.get("allow_l2_patch"):
        raise PeerOffloadError(f"Peer '{pid}' does not have allow_l2_patch enabled for write scene '{sc}'", config_error=True)
    if mode == "l1_stateless" and sc not in set(pcfg.get("allowed_scenes") or DEFAULT_ALLOWED_SCENES):
        raise PeerOffloadError(f"Scene '{sc}' is not in allowed_scenes for peer '{pid}'", config_error=True)

    ctx_files, pack_warns = pack_context_files(cwd, files)
    owned_rel = sorted(ctx_files.keys()) if mode == "l2_patch" else []
    eff_model = str(model or pcfg.get("default_model") or "").strip()
    if eff_model and backends.is_forbidden_model(eff_model)[0]:
        raise PeerOffloadError(f"Forbidden flagship model rejected for peer '{pid}': {eff_model}", config_error=True)

    payload: dict[str, Any] = {
        "protocol_version": PEER_PROTOCOL_VERSION,
        "mode": mode,
        "scene": sc,
        "prompt": str(prompt or ""),
        "model": eff_model,
        "context_files": ctx_files,
        "owned_files": owned_rel,
        "max_chars": min(int(max_chars or 8000), MAX_PEER_OUTPUT_CHARS),
        "timeout_sec": min(int(timeout or 90), MAX_PEER_TIMEOUT_SEC),
    }
    t0 = time.monotonic()
    try:
        status, data = _peer_http_json(
            "POST",
            "/peer/v1/run",
            peer_cfg=pcfg,
            token=token,
            body_obj=payload,
            timeout=float(min(int(timeout or 90), MAX_PEER_TIMEOUT_SEC) + 10),
        )
    except PeerOffloadError as exc:
        dur = round((time.monotonic() - t0) * 1000)
        if exc.config_error:
            return {"ok": False, "config_error": str(exc), "duration_ms": dur, "parsed": {}, "warnings": pack_warns}
        if exc.timed_out:
            return {"ok": False, "timed_out": True, "error": str(exc), "duration_ms": dur, "parsed": {}, "warnings": pack_warns}
        return {"ok": False, "error": str(exc), "duration_ms": dur, "parsed": {}, "warnings": pack_warns}

    dur = int(data.get("duration_ms") or round((time.monotonic() - t0) * 1000))
    if status in (401, 403):
        return {
            "ok": False,
            "config_error": str(data.get("error") or f"peer_auth_or_policy_denied_http_{status}"),
            "duration_ms": dur,
            "parsed": {},
            "warnings": pack_warns,
        }
    if status == 429:
        return {
            "ok": False,
            "error": f"HTTP 429 {data.get('error') or 'peer_quota_exceeded'}",
            "duration_ms": dur,
            "parsed": {},
            "warnings": pack_warns,
        }
    if status != 200 or not data.get("ok"):
        return {
            "ok": False,
            "error": str(data.get("error") or f"peer_http_{status}"),
            "duration_ms": dur,
            "parsed": {"text": str(data.get("text") or ""), "turns": int(data.get("turns") or 0)},
            "warnings": pack_warns,
        }

    text_out = str(data.get("text") or "")
    if mode == "l2_patch":
        patch_diff = str(data.get("patch_diff") or "")
        p_ok, p_err = validate_l2_patch_diff(patch_diff, owned_rel)
        if not p_ok:
            return {
                "ok": False,
                "error": f"[PEER_PATCH_REJECTED] {p_err}",
                "duration_ms": dur,
                "parsed": {},
                "warnings": pack_warns,
            }
        if patch_diff:
            text_out = (text_out + "\n\n```diff\n" + patch_diff.rstrip() + "\n```").strip()

    parsed = {
        "text": text_out,
        "turns": max(1, int(data.get("turns") or 1)),
        "input_tokens": max(0, int(data.get("input_tokens") or 0)),
        "output_tokens": max(0, int(data.get("output_tokens") or 0)),
        "cache_read_tokens": max(0, int(data.get("cache_read_tokens") or 0)),
        "cache_write_tokens": max(0, int(data.get("cache_write_tokens") or 0)),
        "reasoning_tokens": max(0, int(data.get("reasoning_tokens") or 0)),
        "cost_usd": float(data.get("cost_usd") or 0.0),
        "cost_from_provider": data.get("cost_from_provider"),
        "resolved_model": str(data.get("resolved_model") or "").strip() or None,
        "stop_reason": data.get("stop_reason"),
    }
    return {
        "ok": True,
        "duration_ms": dur,
        "parsed": parsed,
        "warnings": pack_warns + list(data.get("warnings") or []),
    }


# ---------------------------------------------------------------------------
# Peer Server (`offload.py serve`)
# ---------------------------------------------------------------------------

def _load_authorized_peers(
    *,
    peers_file: pathlib.Path | None = None,
    user_config: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Load authorized client peer definitions (`token_sha256` or `token_env`)."""
    env_map = env if env is not None else os.environ
    raw_clients: dict[str, Any] = {}
    pfile = peers_file or (backends.user_config_path().parent / "peers.json")
    if pfile.is_file():
        try:
            loaded = json.loads(pfile.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw_clients.update(loaded.get("clients") if isinstance(loaded.get("clients"), dict) else loaded)
        except Exception:
            pass
    cfg = user_config if isinstance(user_config, dict) else backends.load_user_config()
    psec = cfg.get("peers") if isinstance(cfg.get("peers"), dict) else {}
    if isinstance(psec.get("clients"), dict):
        raw_clients.update(psec["clients"])

    out: dict[str, dict[str, Any]] = {}
    for raw_id, cdef in raw_clients.items():
        if not isinstance(cdef, dict):
            continue
        try:
            pid = validate_peer_id(raw_id)
        except ValueError:
            continue
        digest = str(cdef.get("token_sha256") or "").strip().lower()
        if not digest:
            tenv = str(cdef.get("token_env") or "").strip()
            if tenv and _ENV_VAR_RE.match(tenv):
                tval = str(env_map.get(tenv) or "").strip()
                if len(tval) >= 32:
                    digest = sha256_hex(tval)
        if not _SHA256_RE.match(digest):
            continue
        out[pid] = {
            "peer_id": pid,
            "token_sha256": digest,
            "allowed_scenes": tuple(str(s).strip().lower() for s in (cdef.get("allowed_scenes") or DEFAULT_ALLOWED_SCENES)),
            "allow_l2_patch": bool(cdef.get("allow_l2_patch", False)),
            "max_daily_runs": max(1, min(10000, int(cdef.get("max_daily_runs") or 100))),
            "max_rpm": max(1, min(120, int(cdef.get("max_rpm") or 12))),
        }
    return out


def _reserve_peer_quota(
    state_dir: pathlib.Path,
    peer_id: str,
    *,
    max_daily_runs: int,
    max_rpm: int,
    now: float | None = None,
) -> tuple[bool, dict[str, Any]]:
    """Atomically reserve 1 peer run against UTC daily and 60s RPM quotas."""
    ts = time.time() if now is None else float(now)
    day_key = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    qpath = pathlib.Path(state_dir) / "peer_quota.json"
    qlock = pathlib.Path(state_dir) / "peer_quota.json.lock"
    platform_io.ensure_private_dir(qpath.parent)
    with platform_io.file_lock(qlock):
        data: dict[str, Any] = {}
        if qpath.is_file():
            try:
                loaded = json.loads(qpath.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                data = {}
        peers_q = data.setdefault("peers", {})
        rec = peers_q.get(peer_id) if isinstance(peers_q.get(peer_id), dict) else {}
        if rec.get("day") != day_key:
            rec["day"] = day_key
            rec["daily_count"] = 0
        recent_ts = [float(t) for t in (rec.get("recent_ts") or []) if (ts - float(t)) < 60.0]
        daily_cnt = int(rec.get("daily_count") or 0)
        if daily_cnt >= max_daily_runs:
            return False, {"reason": "daily_quota_exceeded", "daily_remaining": 0, "rpm_remaining": max(0, max_rpm - len(recent_ts))}
        if len(recent_ts) >= max_rpm:
            return False, {"reason": "rpm_quota_exceeded", "daily_remaining": max(0, max_daily_runs - daily_cnt), "rpm_remaining": 0}
        rec["daily_count"] = daily_cnt + 1
        recent_ts.append(ts)
        rec["recent_ts"] = recent_ts
        peers_q[peer_id] = rec
        tmp = qpath.with_name(f".{qpath.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        if not platform_io.is_windows():
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        platform_io.atomic_replace(tmp, qpath)
        return True, {
            "daily_remaining": max(0, max_daily_runs - rec["daily_count"]),
            "rpm_remaining": max(0, max_rpm - len(recent_ts)),
        }


def _scrubbed_env_context() -> dict[str, str]:
    """Return scrubbed environment snapshot stripping AO peer/web secrets."""
    return {
        k: v
        for k, v in os.environ.items()
        if k not in _SCRUB_ENV_EXACT and not any(k.startswith(pref) for pref in _SCRUB_ENV_PREFIXES)
    }


def _materialize_context_files(tmp_dir: pathlib.Path, ctx_files: Any) -> tuple[bool, list[str], str]:
    if ctx_files is None:
        return True, [], ""
    if not isinstance(ctx_files, dict):
        return False, [], "context_files must be an object mapping relative path -> text"
    if len(ctx_files) > MAX_CONTEXT_FILES:
        return False, [], f"too_many_context_files (max {MAX_CONTEXT_FILES})"
    total_b = 0
    written: list[str] = []
    root = tmp_dir.resolve()
    for raw_rel, content in ctx_files.items():
        ok, clean = _is_safe_rel_path(str(raw_rel))
        if not ok:
            return False, [], f"unsafe_context_path:{raw_rel}"
        if not isinstance(content, str) or "\x00" in content:
            return False, [], f"invalid_context_content:{clean}"
        b = content.encode("utf-8")
        total_b += len(b)
        if total_b > MAX_CONTEXT_TOTAL_BYTES:
            return False, [], "context_files_size_exceeded"
        dest = (root / clean).resolve()
        try:
            dest.relative_to(root)
        except ValueError:
            return False, [], f"path_escape:{clean}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b)
        written.append(clean)
    return True, written, ""


def create_peer_server(
    *,
    run_offload_fn: Callable[..., Any],
    host: str = "127.0.0.1",
    port: int = DEFAULT_PEER_PORT,
    lan: bool = False,
    tls_cert: str | None = None,
    tls_key: str | None = None,
    allow_insecure_lan: bool = False,
    allowed_scenes: tuple[str, ...] = DEFAULT_ALLOWED_SCENES,
    allow_l2_patch: bool = False,
    local_backend: str | None = None,
    max_daily_runs: int = 100,
    max_rpm: int = 12,
    peers_file: pathlib.Path | None = None,
    state_dir: pathlib.Path | None = None,
    user_config: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
) -> http.server.ThreadingHTTPServer:
    """Create a hardened opt-in peer offload HTTP/TLS server (injected `run_offload_fn`)."""
    norm_host = str(host or "127.0.0.1").strip()
    if lan:
        if norm_host in ("", "127.0.0.1", "localhost"):
            norm_host = "0.0.0.0"
        if not (tls_cert and tls_key) and not allow_insecure_lan:
            raise ValueError("Refusing --lan peer server without --tls-cert/--tls-key (or explicit --allow-insecure-lan)")
    elif norm_host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(f"Peer server host must be loopback unless --lan is set, got {norm_host!r}")

    tls_ctx = None
    tls_sha = ""
    if bool(tls_cert) != bool(tls_key):
        raise ValueError("--tls-cert and --tls-key must be provided together")
    if tls_cert and tls_key:
        tls_ctx, tls_sha = ui_auth.build_tls_context(tls_cert, tls_key)

    eff_state = state_dir or (backends.resolve_state_root() / "state")
    srv_allowed_scenes = tuple(s for s in allowed_scenes if s not in ALWAYS_BLOCKED_SCENES)
    rate_limiter = ui_auth.AuthRateLimiter()
    run_sem = threading.Semaphore(MAX_SERVER_CONCURRENCY)

    class PeerHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _authenticate_peer(self) -> tuple[dict[str, Any] | None, int]:
            client_ip = str(self.client_address[0] if self.client_address else "")
            allowed, retry = rate_limiter.check(client_ip)
            if not allowed:
                return None, retry
            raw_pid = str(self.headers.get("X-AO-Peer-Id") or "").strip().lower()
            auth_h = str(self.headers.get("Authorization") or "").strip()
            bearer = auth_h[7:].strip() if auth_h.lower().startswith("bearer ") else ""
            incoming_sha = sha256_hex(bearer) if bearer else ""
            peers_map = _load_authorized_peers(peers_file=peers_file, user_config=user_config, env=env)
            peer = peers_map.get(raw_pid)
            expected_sha = peer["token_sha256"] if peer is not None else _DUMMY_SHA256
            ok = bool(peer is not None and incoming_sha and secrets.compare_digest(incoming_sha, expected_sha))
            if ok:
                rate_limiter.record_success(client_ip)
                return peer, 0
            r_after = rate_limiter.record_failure(client_ip)
            return None, r_after

        def do_GET(self) -> None:  # noqa: N802
            if urllib.parse.urlparse(self.path).path != "/peer/v1/health":
                self._send_json(404, {"ok": False, "error": "not_found"})
                return
            peer, retry = self._authenticate_peer()
            if peer is None:
                if retry > 0:
                    self._send_json(429, {"ok": False, "error": "rate_limited", "retry_after_sec": retry})
                else:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            eff_scenes = sorted(set(srv_allowed_scenes) & set(peer["allowed_scenes"]))
            self._send_json(
                200,
                {
                    "ok": True,
                    "protocol_version": PEER_PROTOCOL_VERSION,
                    "peer_id": peer["peer_id"],
                    "capabilities": {
                        "allowed_scenes": eff_scenes,
                        "l2_patch": bool(allow_l2_patch and peer["allow_l2_patch"]),
                    },
                },
            )

        def do_POST(self) -> None:  # noqa: N802
            if urllib.parse.urlparse(self.path).path != "/peer/v1/run":
                self._send_json(404, {"ok": False, "error": "not_found"})
                return
            peer, retry = self._authenticate_peer()
            if peer is None:
                if retry > 0:
                    self._send_json(429, {"ok": False, "error": "rate_limited", "retry_after_sec": retry})
                else:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            # Anti-loop hop check: a peer server NEVER forwards to another peer, and rejects hopped calls if already hopped > 1
            raw_hop = str(self.headers.get("X-AO-Peer-Hop") or "").strip()
            try:
                hop_n = int(raw_hop) if raw_hop else 0
            except ValueError:
                hop_n = 99
            if hop_n > 1:
                self._send_json(400, {"ok": False, "error": "peer_hop_loop_blocked"})
                return
            ct = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ct != "application/json":
                self._send_json(400, {"ok": False, "error": "json_content_type_required"})
                return
            try:
                clen = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                clen = 0
            if clen <= 0 or clen > MAX_REQUEST_BYTES:
                self._send_json(400, {"ok": False, "error": "invalid_body_size"})
                return
            try:
                body = json.loads(self.rfile.read(clen).decode("utf-8"))
                if not isinstance(body, dict):
                    raise ValueError("json_object_required")
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": f"invalid_json:{exc}"})
                return

            mode = str(body.get("mode") or "l1_stateless").strip().lower()
            scene = str(body.get("scene") or "research").strip().lower()
            prompt = str(body.get("prompt") or "").strip()
            req_model = str(body.get("model") or "").strip()
            if not prompt or len(prompt) > 32000:
                self._send_json(400, {"ok": False, "error": "invalid_prompt"})
                return
            if scene in ALWAYS_BLOCKED_SCENES:
                self._send_json(403, {"ok": False, "error": "scene_forbidden"})
                return
            if mode == "l2_patch":
                if not (allow_l2_patch and peer["allow_l2_patch"]) or scene != "exec":
                    self._send_json(403, {"ok": False, "error": "l2_patch_not_allowed"})
                    return
                if not local_backend or local_backend not in L2_SANDBOXED_BACKENDS:
                    self._send_json(403, {"ok": False, "error": "l2_requires_sandboxed_backend"})
                    return
            elif mode == "l1_stateless":
                eff_scenes = set(srv_allowed_scenes) & set(peer["allowed_scenes"])
                if scene not in eff_scenes:
                    self._send_json(403, {"ok": False, "error": f"scene_not_allowed:{scene}"})
                    return
            else:
                self._send_json(400, {"ok": False, "error": "invalid_mode"})
                return

            if req_model and backends.is_forbidden_model(req_model)[0]:
                self._send_json(403, {"ok": False, "error": "flagship_forbidden"})
                return

            if not run_sem.acquire(blocking=False):
                self._send_json(429, {"ok": False, "error": "peer_server_busy"})
                return
            try:
                q_ok, q_info = _reserve_peer_quota(
                    eff_state,
                    peer["peer_id"],
                    max_daily_runs=min(max_daily_runs, peer["max_daily_runs"]),
                    max_rpm=min(max_rpm, peer["max_rpm"]),
                )
                if not q_ok:
                    self._send_json(429, {"ok": False, "error": q_info["reason"], "quota": q_info})
                    return

                req_timeout = min(max(10, int(body.get("timeout_sec") or 60)), MAX_PEER_TIMEOUT_SEC)
                req_max_chars = min(max(200, int(body.get("max_chars") or 8000)), MAX_PEER_OUTPUT_CHARS)
                owned_raw = body.get("owned_files") if isinstance(body.get("owned_files"), list) else []

                with tempfile.TemporaryDirectory(prefix="ao-peer-exec-") as tmp_s:
                    tmp_p = pathlib.Path(tmp_s)
                    mat_ok, mat_files, mat_err = _materialize_context_files(tmp_p, body.get("context_files"))
                    if not mat_ok:
                        self._send_json(400, {"ok": False, "error": mat_err})
                        return
                    owned_clean: list[str] = []
                    if mode == "l2_patch":
                        for f in owned_raw:
                            fok, frel = _is_safe_rel_path(str(f))
                            if not fok:
                                self._send_json(400, {"ok": False, "error": f"unsafe_owned_file:{f}"})
                                return
                            owned_clean.append(frel)
                        if not owned_clean:
                            self._send_json(400, {"ok": False, "error": "owned_files_required_for_l2"})
                            return
                        # Establish clean git baseline inside ephemeral tmp_dir
                        git_env = {
                            **os.environ,
                            "GIT_AUTHOR_NAME": "ao-peer",
                            "GIT_AUTHOR_EMAIL": "ao-peer@local",
                            "GIT_COMMITTER_NAME": "ao-peer",
                            "GIT_COMMITTER_EMAIL": "ao-peer@local",
                        }
                        subprocess.run(["git", "init", "-q"], cwd=tmp_s, env=git_env, check=True, timeout=10)
                        subprocess.run(["git", "add", "-A"], cwd=tmp_s, env=git_env, check=True, timeout=10)
                        subprocess.run(
                            ["git", "commit", "-q", "--allow-empty", "-m", "base"],
                            cwd=tmp_s,
                            env=git_env,
                            check=True,
                            timeout=10,
                        )

                    # Force local non-remote backend and forbid brain/external/web
                    chosen_backend = local_backend
                    if chosen_backend == "remote":
                        chosen_backend = None
                    t0 = time.monotonic()
                    _PEER_EXEC_CTX.in_peer_server = True
                    try:
                        res = run_offload_fn(
                            prompt,
                            scene=scene,
                            cwd=tmp_s,
                            backend=chosen_backend,
                            files=(owned_clean if mode == "l2_patch" else mat_files) or None,
                            model=req_model or None,
                            allow_brain=False,
                            allow_default_model=False,
                            web=False,
                            allow_external=False,
                            max_chars=req_max_chars,
                            timeout=req_timeout,
                        )
                    finally:
                        _PEER_EXEC_CTX.in_peer_server = False
                    dur = int(getattr(res, "duration_ms", 0) or round((time.monotonic() - t0) * 1000))
                    obs_m = getattr(res, "resolved_model", None) or getattr(res, "model", None)
                    if obs_m and backends.is_forbidden_model(str(obs_m))[0]:
                        self._send_json(403, {"ok": False, "error": "flagship_forbidden"})
                        return

                    patch_diff = ""
                    if mode == "l2_patch" and getattr(res, "ok", False):
                        diff_p = subprocess.run(
                            ["git", "diff", "--no-ext-diff", "--no-color"],
                            cwd=tmp_s,
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            timeout=10,
                        )
                        patch_diff = diff_p.stdout or ""
                        v_ok, v_err = validate_l2_patch_diff(patch_diff, owned_clean)
                        if not v_ok:
                            self._send_json(403, {"ok": False, "error": f"l2_patch_policy_violation:{v_err}"})
                            return

                    safe_text = ui_auth.redact_remote_text(str(getattr(res, "text", "") or "")[:req_max_chars])
                    safe_err = ui_auth.redact_remote_text(str(getattr(res, "error", "") or "")[:240])
                    self._send_json(
                        200,
                        {
                            "ok": bool(getattr(res, "ok", False)),
                            "mode": mode,
                            "text": safe_text,
                            "patch_diff": ui_auth.redact_remote_text(patch_diff) if patch_diff else "",
                            "backend": str(getattr(res, "backend", "") or ""),
                            "model": str(getattr(res, "model", "") or ""),
                            "resolved_model": str(obs_m or "") or None,
                            "resolved_model_observable": bool(getattr(res, "resolved_model_observable", False)),
                            "duration_ms": dur,
                            "turns": int(getattr(res, "turns", 1) or 1),
                            "input_tokens": int(getattr(res, "input_tokens", 0) or 0),
                            "output_tokens": int(getattr(res, "output_tokens", 0) or 0),
                            "cache_read_tokens": int(getattr(res, "cache_read_tokens", 0) or 0),
                            "cache_write_tokens": int(getattr(res, "cache_write_tokens", 0) or 0),
                            "reasoning_tokens": int(getattr(res, "reasoning_tokens", 0) or 0),
                            "cost_usd": float(getattr(res, "cost_usd", 0.0) or 0.0),
                            "cost_from_provider": getattr(res, "cost_from_provider", None),
                            "error": safe_err,
                            "quota": q_info,
                        },
                    )
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)[:240]})
            finally:
                run_sem.release()

    srv = http.server.ThreadingHTTPServer((norm_host, int(port)), PeerHandler)
    if tls_ctx is not None:
        srv.socket = tls_ctx.wrap_socket(srv.socket, server_side=True)
    srv._ao_peer_tls_sha256 = tls_sha  # type: ignore[attr-defined]
    return srv


def collect_peers_ui_summary(
    *,
    user_config: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
    access_context: str = "local",
) -> list[dict[str, Any]]:
    """Return sanitized peer cards for Web UI snapshot (masks private URLs remotely)."""
    env_map = env if env is not None else os.environ
    peers = get_remote_peers(user_config)
    rows: list[dict[str, Any]] = []
    for pid, pcfg in sorted(peers.items()):
        url_disp = pcfg["url"]
        if access_context == "remote":
            url_disp = f"peer#{hashlib.sha256(url_disp.encode('utf-8')).hexdigest()[:8]}"
        tenv = pcfg.get("token_env") or ""
        rows.append(
            {
                "id": pid,
                "url": url_disp,
                "is_https": bool(pcfg["is_https"]),
                "tls_pinned": bool(pcfg.get("tls_cert_sha256")),
                "token_env": tenv,
                "token_env_set": bool(tenv and str(env_map.get(tenv) or "").strip()),
                "default_model": pcfg.get("default_model") or "",
                "capability_band": pcfg.get("capability_band") or "read",
                "billing": pcfg.get("billing") or "subscription",
                "allowed_scenes": list(pcfg.get("allowed_scenes") or ()),
                "allow_l2_patch": bool(pcfg.get("allow_l2_patch", False)),
            }
        )
    return rows
