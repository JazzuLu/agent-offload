#!/usr/bin/env python3
"""Dual-mode Local/Remote Web UI authentication, TLS/proxy guards, and privilege policy.

Strict leaf module (`LEAF_MODULES` compliant: imports only Python stdlib + `platform_io`).
Never imports `runner`, `jobs`, `council`, `mcp_server`, `ui`, or `offload`.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import json
import os
import pathlib
import re
import secrets
import socket
import ssl
import threading
import time
import urllib.parse
from collections import deque
from typing import Any

import platform_io

REMOTE_SESSION_COOKIE_NAME = "ao_remote_session"
REMOTE_SESSION_TTL_SEC = 7 * 24 * 3600  # 7 days
REMOTE_SESSION_MAX_SKEW_SEC = 60
BOOTSTRAP_TICKET_TTL_SEC = 300  # 5 minutes
BOOTSTRAP_TICKET_MAX_SKEW_SEC = 30

RATE_LIMIT_MAX_FAILS = 10
RATE_LIMIT_WINDOW_SEC = 300
RATE_LIMIT_MAX_BUCKETS = 256
RATE_LIMIT_GLOBAL_MAX_FAILS = 200

LOOPBACK_HOSTNAMES = frozenset({"127.0.0.1", "localhost", "::1"})
LAN_WILDCARD_HOSTS = frozenset({"0.0.0.0", "::"})
REJECTED_HOSTNAMES = frozenset({"0.0.0.0", "::", "[::]"})

PROXY_FORWARD_HEADERS = frozenset({
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-forwarded-port",
    "forwarded",
    "via",
    "cf-connecting-ip",
    "x-real-ip",
    "true-client-ip",
})

_WEB_KEY_ENV_RE = re.compile(r"^[A-Za-z0-9._~-]{32,256}$")
_WEB_KEY_FILE_RE = re.compile(r"^[0-9a-fA-F]{64,128}$")
_REMOTE_SESSION_RE = re.compile(r"^v1\.([0-9a-f]{24})\.([0-9]{10,12})\.([0-9a-f]{64})$")
_BOOTSTRAP_TICKET_RE = re.compile(r"^v1\.([0-9a-f]{16})\.([0-9]{10,12})\.([0-9a-f]{64})$")
_ALLOW_HOST_RE = re.compile(r"^[A-Za-z0-9.\-:\[\]]{1,253}$")

_SECRET_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{12,})"), "[REDACTED]"),
    (re.compile(r"\b(ghp_[A-Za-z0-9]{16,}|gho_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})"), "[REDACTED]"),
    (re.compile(r"\b(AIza[0-9A-Za-z\-_]{20,})"), "[REDACTED]"),
    (re.compile(r"\b(xox[baprs]-[A-Za-z0-9\-]{12,})"), "[REDACTED]"),
    (re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)([?&](?:api_key|key|token|ticket)=)[^&\s\"']+"), r"\1[REDACTED]"),
)

# Declarative, fail-closed endpoint privilege table.
# Tiers:
# - "public": Host-checked only (favicon, login/logout)
# - "read_safe" (R0): Auth required; remote responses redacted
# - "remote_safe_write" (R1): Auth + CSRF required; subject to payload-level guards
# - "local_only" (L1): HTTP 403 `remote_privilege_locked` when access_context == "remote"
# - "cli_only" (C0): HTTP 403 `cli_only_mutation` ALWAYS (local & remote)
EXACT_ENDPOINT_POLICY: dict[tuple[str, str], str] = {
    # Public
    ("GET", "/favicon.svg"): "public",
    ("GET", "/favicon.ico"): "public",
    ("POST", "/api/auth/login"): "public",
    ("POST", "/api/auth/logout"): "public",
    # Tier R0: Read-safe
    ("GET", "/api/health"): "read_safe",
    ("GET", "/api/overview"): "read_safe",
    ("GET", "/api/optimize/plan"): "read_safe",
    ("GET", "/api/optimize/history"): "read_safe",
    ("GET", "/api/plugins"): "read_safe",
    ("GET", "/api/jobs"): "read_safe",
    ("GET", "/api/doctor"): "read_safe",
    ("GET", "/api/config/workbench"): "read_safe",
    ("GET", "/api/config/export"): "read_safe",
    # Tier L1: Local-only reads
    ("GET", "/api/trace"): "local_only",
    # Tier R1: Remote-safe operational writes (some have additional payload-level guards)
    ("POST", "/api/feedback"): "remote_safe_write",
    ("POST", "/api/jobs/dismiss-stale"): "remote_safe_write",
    ("POST", "/api/optimize/ack"): "remote_safe_write",
    ("POST", "/api/optimize/apply"): "remote_safe_write",
    ("POST", "/api/optimize/rollback"): "remote_safe_write",
    ("POST", "/api/routing/pin"): "remote_safe_write",
    ("POST", "/api/routing/prefs"): "remote_safe_write",
    ("POST", "/api/scores/reset"): "remote_safe_write",
    ("POST", "/api/slo/reset"): "remote_safe_write",
    ("POST", "/api/playground/run"): "remote_safe_write",
    ("POST", "/api/update/snooze"): "remote_safe_write",
    # Tier L1: Local-only high-risk host / security / config mutations
    ("POST", "/api/ui/stop"): "local_only",
    ("POST", "/api/ui/prefs"): "local_only",
    ("POST", "/api/ui/rotate-key"): "local_only",
    ("POST", "/api/pools/update"): "local_only",
    ("POST", "/api/pools/smoke"): "local_only",
    ("POST", "/api/pools/discover"): "local_only",
    ("POST", "/api/backends/config"): "local_only",
    ("POST", "/api/policy/update"): "local_only",
    ("POST", "/api/policy/clear"): "local_only",
    ("POST", "/api/guardrails/config"): "local_only",
    ("POST", "/api/scores/unblock"): "local_only",
    ("POST", "/api/plugins/toggle"): "local_only",
    ("POST", "/api/plugins/preset"): "local_only",
    ("POST", "/api/plugins/check-updates"): "local_only",
    ("POST", "/api/plugins/update"): "local_only",
    ("POST", "/api/plugins/pin"): "local_only",
    ("POST", "/api/plugins/rollback"): "local_only",
    ("POST", "/api/fingerprint/run"): "local_only",
    ("POST", "/api/fingerprint/baseline"): "local_only",
    ("POST", "/api/update/prefs"): "local_only",
    ("POST", "/api/optimize/policy"): "local_only",
    ("POST", "/api/optimize/tombstone/clear"): "local_only",
    ("POST", "/api/peers/probe"): "local_only",
    ("POST", "/api/storage/cleanup"): "local_only",
    ("POST", "/api/config/restore-backup"): "local_only",
    ("GET", "/api/sessions/detail"): "local_only",
    ("POST", "/api/sessions/policy"): "local_only",
    ("POST", "/api/sessions/pin"): "local_only",
    ("POST", "/api/sessions/clean"): "local_only",
    ("POST", "/api/sessions/restore"): "local_only",
    ("POST", "/api/sessions/delete-backup"): "local_only",
    ("POST", "/api/sessions/prune"): "local_only",
    # Tier C0: CLI-only ALWAYS
    ("POST", "/api/plugins/install"): "cli_only",
    ("POST", "/api/plugins/add"): "cli_only",
    ("POST", "/api/plugins/rm"): "cli_only",
    ("POST", "/api/plugins/remove"): "cli_only",
}

LOCKED_REMOTE_ACTION_GROUPS: tuple[str, ...] = (
    "ui_service",
    "ui_rotate_key",
    "pools_edit",
    "pools_smoke",
    "pools_discover",
    "backends_config",
    "policy_edit",
    "guardrails_config",
    "guardrail_resets",
    "scores_unblock",
    "plugins_toggle",
    "plugins_preset",
    "plugins_check_updates",
    "plugins_update",
    "plugins_pin",
    "plugins_rollback",
    "update_prefs",
    "optimize_policy",
    "optimize_tombstone_clear",
    "optimize_force_rollback",
    "peers_probe",
    "storage_cleanup",
    "config_restore_backup",
    "session_hygiene",
    "trace_read",
)


def resolve_endpoint_tier(method: str, path: str) -> str:
    """Resolve the privilege tier for `(method, path)` fail-closed."""
    m = str(method or "").upper()
    p = str(path or "")
    exact = EXACT_ENDPOINT_POLICY.get((m, p))
    if exact is not None:
        return exact
    if m == "GET" and p.startswith("/api/jobs/") and len(p) > len("/api/jobs/"):
        return "read_safe"
    if m == "POST" and p.startswith("/api/jobs/"):
        if p.endswith("/dismiss") or p.endswith("/cancel") or p.endswith("/resume") or p.endswith("/secret"):
            return "remote_safe_write"
    if m == "POST" and p.startswith("/api/reset/"):
        return "local_only"
    # Fail-closed default for any unknown API route
    if p.startswith("/api/"):
        return "unknown"
    return "unknown"


def is_loopback_ip(addr: str) -> bool:
    """Return True iff `addr` is an IPv4/IPv6 loopback address (incl. ::ffff:127.0.0.0/8)."""
    raw = str(addr or "").strip()
    if not raw:
        return False
    # Strip IPv6 zone identifier (e.g. ::1%lo0) and brackets
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    raw = raw.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped.is_loopback
    return ip.is_loopback


def normalize_client_ip_bucket(addr: str) -> str:
    """Normalize client IP into a rate-limit bucket (IPv4 exact, IPv6 /64 network)."""
    raw = str(addr or "").strip()
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    raw = raw.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return "unknown"
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.IPv6Network((ip, 64), strict=False))
    return str(ip)


def has_proxy_headers(headers: Any) -> bool:
    """Return True if any reverse-proxy forwarding header is present."""
    if headers is None:
        return False
    try:
        keys = headers.keys()
    except Exception:
        return False
    for k in keys:
        if str(k).strip().lower() in PROXY_FORWARD_HEADERS:
            return True
    return False


def extract_client_ip(peer_addr: str, headers: Any, *, trust_proxy: bool) -> str:
    """Extract client IP using exact rightmost XFF entry ONLY when trust_proxy & loopback peer."""
    if trust_proxy and is_loopback_ip(peer_addr) and headers is not None:
        xff = str(headers.get("X-Forwarded-For") or "").strip()
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            if parts:
                return parts[-1]
        xri = str(headers.get("X-Real-IP") or "").strip()
        if xri:
            return xri
    return str(peer_addr or "")


def parse_host_header(raw_host: str, *, default_port: int) -> tuple[str, int] | None:
    """Parse RFC Host header into `(hostname_lower, port)`; rejects malformed/userinfo/wildcard."""
    text = str(raw_host or "").strip().lower()
    if not text or "/" in text or "@" in text or " " in text or "\t" in text:
        return None
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            return None
        host = text[1:end]
        rest = text[end + 1 :]
        if not rest:
            port = default_port
        elif rest.startswith(":"):
            try:
                port = int(rest[1:])
            except ValueError:
                return None
        else:
            return None
    elif text.count(":") == 1:
        host, port_s = text.rsplit(":", 1)
        try:
            port = int(port_s)
        except ValueError:
            return None
    elif ":" in text:
        # Unbracketed IPv6 is invalid in HTTP Host header
        return None
    else:
        host = text
        port = default_port
    if not host or not (1 <= port <= 65535):
        return None
    if host in REJECTED_HOSTNAMES:
        return None
    return host, port


def validate_public_url(raw: str | None) -> dict[str, Any] | None:
    """Validate `--public-url` / `AGENT_OFFLOAD_WEB_URL` fail-closed."""
    text = str(raw or "").strip()
    if not text:
        return None
    parsed = urllib.parse.urlparse(text)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError("public_url must use http:// or https://")
    if parsed.username or parsed.password:
        raise ValueError("public_url must not contain embedded credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("public_url must not contain query or fragment")
    if parsed.path not in ("", "/"):
        raise ValueError("public_url path must be empty or '/'")
    host = (parsed.hostname or "").strip().lower()
    if not host or host in REJECTED_HOSTNAMES:
        raise ValueError(f"Invalid public_url host: {host!r}")
    port = parsed.port
    default_port = 443 if scheme == "https" else 80
    effective_port = default_port if port is None else int(port)
    if not (1 <= effective_port <= 65535):
        raise ValueError(f"Invalid public_url port: {effective_port}")
    host_disp = f"[{host}]" if ":" in host else host
    netloc = host_disp if effective_port == default_port else f"{host_disp}:{effective_port}"
    return {
        "url": f"{scheme}://{netloc}",
        "scheme": scheme,
        "host": host,
        "port": effective_port,
        "netloc": netloc,
        "is_https": scheme == "https",
    }


def detect_local_lan_ips() -> list[str]:
    """Best-effort stdlib discovery of non-loopback LAN interface IPs."""
    ips: set[str] = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))
            ip_s = s.getsockname()[0]
            if ip_s and not is_loopback_ip(ip_s) and ip_s not in REJECTED_HOSTNAMES:
                ips.add(ip_s)
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            addr = str(info[4][0]).split("%", 1)[0]
            if not addr or is_loopback_ip(addr) or addr in REJECTED_HOSTNAMES:
                continue
            try:
                parsed = ipaddress.ip_address(addr)
                if not parsed.is_link_local and not parsed.is_multicast and not parsed.is_unspecified:
                    ips.add(str(parsed))
            except ValueError:
                continue
    except OSError:
        pass
    return sorted(ips)


def validate_allow_hosts(raw_hosts: Any) -> tuple[str, ...]:
    """Parse and validate optional `--allow-host` values (comma-separated or iterable)."""
    items: list[str] = []
    if isinstance(raw_hosts, str):
        items = [p.strip().lower() for p in raw_hosts.split(",") if p.strip()]
    elif isinstance(raw_hosts, (list, tuple, set)):
        for entry in raw_hosts:
            for p in str(entry or "").split(","):
                p2 = p.strip().lower()
                if p2:
                    items.append(p2)
    out: list[str] = []
    seen: set[str] = set()
    for h in items:
        h_clean = h[1:-1] if (h.startswith("[") and h.endswith("]")) else h
        if not h_clean or h_clean in REJECTED_HOSTNAMES or not _ALLOW_HOST_RE.match(h):
            raise ValueError(f"Invalid allow_host entry: {h!r}")
        if h_clean not in seen:
            seen.add(h_clean)
            out.append(h_clean)
    return tuple(out)


def validate_listen_config(
    *,
    host: str = "127.0.0.1",
    lan: bool = False,
    tls_cert: str | None = None,
    tls_key: str | None = None,
    public_url: str | None = None,
    trust_proxy: bool = False,
    allow_hosts: Any = (),
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Validate dual-mode listen, TLS, proxy, and Host allowlist settings fail-closed."""
    env_map = env if env is not None else os.environ
    norm_host = str(host or "127.0.0.1").strip()
    if lan:
        if norm_host in ("", "127.0.0.1", "localhost"):
            norm_host = "0.0.0.0"
        elif norm_host == "::1":
            norm_host = "::"
        if norm_host not in LAN_WILDCARD_HOSTS:
            raise ValueError(
                f"In --lan mode, bind host must be wildcard ('0.0.0.0' or '::') so local loopback admin remains reachable; use --allow-host to restrict accepted Host headers (got {norm_host!r})"
            )
    else:
        if norm_host not in LOOPBACK_HOSTNAMES:
            raise ValueError(
                f"Dashboard host must be loopback ({sorted(LOOPBACK_HOSTNAMES)}) unless --lan is set, got {norm_host!r}"
            )

    cert_p = str(tls_cert or "").strip() or None
    key_p = str(tls_key or "").strip() or None
    if bool(cert_p) != bool(key_p):
        raise ValueError("--tls-cert and --tls-key must be provided together")
    if cert_p and key_p:
        if not pathlib.Path(cert_p).is_file():
            raise ValueError(f"TLS certificate file not found: {cert_p}")
        if not pathlib.Path(key_p).is_file():
            raise ValueError(f"TLS key file not found: {key_p}")

    raw_pub = public_url if public_url is not None else env_map.get("AGENT_OFFLOAD_WEB_URL", "")
    pub_info = validate_public_url(raw_pub)
    extra_hosts = validate_allow_hosts(allow_hosts)
    lan_ips = tuple(detect_local_lan_ips()) if lan else ()
    return {
        "host": norm_host,
        "lan": bool(lan),
        "tls": bool(cert_p and key_p),
        "tls_cert": cert_p,
        "tls_key": key_p,
        "public_info": pub_info,
        "public_url": pub_info["url"] if pub_info else None,
        "trust_proxy": bool(trust_proxy),
        "allow_hosts": extra_hosts,
        "lan_ips": lan_ips,
    }


def build_tls_context(tls_cert: str, tls_key: str) -> tuple[ssl.SSLContext, str]:
    """Create a hardened TLS >= 1.2 server SSLContext and return `(ctx, cert_sha256_hex)`."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    if hasattr(ssl, "OP_NO_COMPRESSION"):
        ctx.options |= ssl.OP_NO_COMPRESSION
    ctx.load_cert_chain(certfile=str(tls_cert), keyfile=str(tls_key))
    pem_text = pathlib.Path(tls_cert).read_text(encoding="utf-8", errors="replace")
    m = re.search(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", pem_text, re.DOTALL)
    if not m:
        raise ValueError("TLS certificate PEM does not contain a valid CERTIFICATE block")
    der = ssl.PEM_cert_to_DER_cert(m.group(0))
    cert_sha256 = hashlib.sha256(der).hexdigest()
    return ctx, cert_sha256


def compute_der_sha256(der_bytes: bytes | None) -> str:
    if not der_bytes:
        return ""
    return hashlib.sha256(der_bytes).hexdigest()


def build_local_probe_ssl_context() -> ssl.SSLContext:
    """Create an SSLContext for loopback daemon probes verified explicitly by leaf cert SHA-256."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def tokenless_loopback_allowed(*, lan: bool, trust_proxy: bool, public_info: dict[str, Any] | None) -> bool:
    """Allow v2.12.2 tokenless loopback GET / ONLY in pure default loopback mode."""
    return (not lan) and (not trust_proxy) and (public_info is None)


def is_allowed_host_header(
    raw_host: str,
    *,
    bound_port: int,
    is_tls: bool,
    lan: bool,
    public_info: dict[str, Any] | None,
    allow_hosts: tuple[str, ...] = (),
    lan_ips: tuple[str, ...] = (),
) -> tuple[bool, str]:
    """Validate HTTP `Host` header against loopback/LAN/public allowlists. Returns `(ok, hostname)`."""
    default_port = 443 if (is_tls or (public_info and public_info["is_https"])) else 80
    parsed = parse_host_header(raw_host, default_port=default_port)
    if parsed is None:
        return False, ""
    hostname, port = parsed
    # Always allow loopback on exact bound_port (or default port matching bound_port)
    if hostname in LOOPBACK_HOSTNAMES and port == bound_port:
        return True, hostname
    # Allow public_url host & port (reverse proxy / TLS termination)
    if public_info is not None:
        if hostname == public_info["host"] and port == public_info["port"]:
            return True, hostname
    # When --lan is active, allow detected LAN IPs and explicit --allow-host entries on bound_port
    if lan:
        lan_set = set(lan_ips) | set(allow_hosts)
        if hostname in lan_set and port == bound_port:
            return True, hostname
    return False, ""


def is_allowed_origin_header(
    raw_origin: str,
    *,
    bound_port: int,
    is_tls: bool,
    lan: bool,
    public_info: dict[str, Any] | None,
    allow_hosts: tuple[str, ...] = (),
    lan_ips: tuple[str, ...] = (),
) -> bool:
    """Validate HTTP `Origin` header (empty Origin returns True unless caller requires presence)."""
    origin = str(raw_origin or "").strip()
    if not origin:
        return True
    try:
        p = urllib.parse.urlparse(origin)
        o_scheme = (p.scheme or "").lower()
        o_host = (p.hostname or "").strip().lower()
        o_port = p.port
    except ValueError:
        return False
    if o_scheme not in ("http", "https") or not o_host or o_host in REJECTED_HOSTNAMES:
        return False
    eff_port = (443 if o_scheme == "https" else 80) if o_port is None else int(o_port)
    expected_local_scheme = "https" if is_tls else "http"
    if o_host in LOOPBACK_HOSTNAMES and eff_port == bound_port and o_scheme == expected_local_scheme:
        return True
    if public_info is not None:
        if o_host == public_info["host"] and eff_port == public_info["port"] and o_scheme == public_info["scheme"]:
            return True
    if lan:
        lan_set = set(lan_ips) | set(allow_hosts)
        if o_host in lan_set and eff_port == bound_port and o_scheme == expected_local_scheme:
            return True
    return False


def classify_access_context(
    *,
    peer_addr: str,
    host_hostname: str,
    headers: Any,
    used_remote_auth: bool = False,
) -> str:
    """Unspoofably classify a request as `'local'` or `'remote'` (fail-closed)."""
    if used_remote_auth:
        return "remote"
    if not is_loopback_ip(peer_addr):
        return "remote"
    if str(host_hostname or "").strip().lower() not in LOOPBACK_HOSTNAMES:
        return "remote"
    if has_proxy_headers(headers):
        return "remote"
    return "local"


def validate_web_key_strength(raw_key: str) -> str:
    """Validate high-entropy web key (env-provided or generated)."""
    key = str(raw_key or "").strip()
    if not _WEB_KEY_ENV_RE.match(key) or len(set(key)) < 10:
        raise ValueError(
            "weak_web_key: AGENT_OFFLOAD_WEB_KEY must be 32..256 ASCII URL-safe chars with >= 10 distinct characters"
        )
    return key


def web_key_path(state_dir: pathlib.Path) -> pathlib.Path:
    return pathlib.Path(state_dir) / "ui_web_key"


def web_key_lock_path(state_dir: pathlib.Path) -> pathlib.Path:
    return pathlib.Path(state_dir) / "ui_web_key.lock"


def _atomic_write_private(path: pathlib.Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    tmp.write_text(content, encoding="utf-8")
    if os.name == "posix":
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    platform_io.atomic_replace(tmp, path)


class WebKeyManager:
    """Manages high-entropy remote web key with lock-free stat hot-reload on file rotation."""

    def __init__(
        self,
        state_dir: pathlib.Path,
        *,
        env: dict[str, str] | None = None,
        ensure_key: bool = False,
    ) -> None:
        self._state_dir = pathlib.Path(state_dir)
        self._env = env if env is not None else os.environ
        self._lock = threading.Lock()
        self._cached_stat: tuple[int, int, int] | None = None
        self._cached_key_bytes: bytes = b""
        raw_env = str(self._env.get("AGENT_OFFLOAD_WEB_KEY") or "").strip()
        if raw_env:
            validated = validate_web_key_strength(raw_env)
            self._key_source = "env"
            self._cached_key_bytes = validated.encode("utf-8")
        else:
            self._key_source = "file"
            if ensure_key:
                self.ensure_file_key()
            else:
                self._reload_file_if_changed()

    @property
    def key_source(self) -> str:
        if self._key_source == "env":
            return "env"
        return "file" if self.get_key_bytes() else "none"

    def has_key(self) -> bool:
        return bool(self.get_key_bytes())

    def _reload_file_if_changed(self) -> bytes:
        kpath = web_key_path(self._state_dir)
        try:
            st = kpath.stat()
        except OSError:
            return b""
        sig = (int(st.st_mtime_ns), int(st.st_ino), int(st.st_size))
        if self._cached_stat == sig and self._cached_key_bytes:
            return self._cached_key_bytes
        with self._lock:
            if self._cached_stat == sig and self._cached_key_bytes:
                return self._cached_key_bytes
            try:
                raw = kpath.read_text(encoding="utf-8").strip()
            except OSError:
                return b""
            if _WEB_KEY_FILE_RE.match(raw) or (_WEB_KEY_ENV_RE.match(raw) and len(set(raw)) >= 10):
                b = raw.encode("utf-8")
                self._cached_key_bytes = b
                self._cached_stat = sig
                return b
        return b""

    def get_key_bytes(self) -> bytes:
        if self._key_source == "env":
            return self._cached_key_bytes
        return self._reload_file_if_changed()

    def ensure_file_key(self) -> str:
        if self._key_source == "env":
            return self._cached_key_bytes.decode("utf-8")
        existing = self._reload_file_if_changed()
        if existing:
            return existing.decode("utf-8")
        self._state_dir.mkdir(parents=True, exist_ok=True)
        with platform_io.file_lock(web_key_lock_path(self._state_dir)):
            existing2 = self._reload_file_if_changed()
            if existing2:
                return existing2.decode("utf-8")
            new_key = secrets.token_hex(32)
            _atomic_write_private(web_key_path(self._state_dir), new_key + "\n")
            self._reload_file_if_changed()
            return new_key

    def rotate_key(self) -> str:
        """Generate a new 256-bit key on disk and hot-swap memory reference immediately."""
        if self._key_source == "env":
            raise PermissionError("env_managed_web_key")
        self._state_dir.mkdir(parents=True, exist_ok=True)
        with platform_io.file_lock(web_key_lock_path(self._state_dir)):
            new_key = secrets.token_hex(32)
            kpath = web_key_path(self._state_dir)
            _atomic_write_private(kpath, new_key + "\n")
            try:
                st = kpath.stat()
                sig = (int(st.st_mtime_ns), int(st.st_ino), int(st.st_size))
            except OSError:
                sig = None
            with self._lock:
                self._cached_key_bytes = new_key.encode("utf-8")
                self._cached_stat = sig
            return new_key


def _hmac_hex(key_bytes: bytes, message: str) -> str:
    return hmac.new(key_bytes, message.encode("utf-8"), hashlib.sha256).hexdigest()


def mint_remote_session(key_bytes: bytes, *, now: float | None = None) -> tuple[str, str]:
    """Mint stateless HMAC remote session cookie and its derived CSRF token."""
    if not key_bytes:
        raise ValueError("web_key_unavailable")
    ts = int(time.time() if now is None else now)
    exp = ts + REMOTE_SESSION_TTL_SEC
    nonce = secrets.token_hex(12)  # 24 hex chars
    sig = _hmac_hex(key_bytes, f"sess:v1:{nonce}:{exp}")
    csrf = _hmac_hex(key_bytes, f"csrf:v1:{nonce}:{exp}")[:32]
    return f"v1.{nonce}.{exp}.{sig}", csrf


def verify_remote_session(cookie_val: str, key_bytes: bytes, *, now: float | None = None) -> tuple[bool, str]:
    """Verify stateless HMAC remote session cookie. Returns `(valid, derived_csrf)`."""
    if not cookie_val or not key_bytes:
        return False, ""
    m = _REMOTE_SESSION_RE.match(cookie_val.strip())
    if not m:
        return False, ""
    nonce, exp_s, sig = m.group(1), m.group(2), m.group(3)
    try:
        exp = int(exp_s)
    except ValueError:
        return False, ""
    ts = int(time.time() if now is None else now)
    if exp <= ts or exp > ts + REMOTE_SESSION_TTL_SEC + REMOTE_SESSION_MAX_SKEW_SEC:
        return False, ""
    expected_sig = _hmac_hex(key_bytes, f"sess:v1:{nonce}:{exp}")
    if not secrets.compare_digest(sig, expected_sig):
        return False, ""
    csrf = _hmac_hex(key_bytes, f"csrf:v1:{nonce}:{exp}")[:32]
    return True, csrf


def mint_bootstrap_ticket(key_bytes: bytes, *, now: float | None = None) -> str:
    """Mint a short-lived (300s) HMAC bootstrap ticket for mobile direct links (never exposes master key)."""
    if not key_bytes:
        raise ValueError("web_key_unavailable")
    ts = int(time.time() if now is None else now)
    exp = ts + BOOTSTRAP_TICKET_TTL_SEC
    nonce = secrets.token_hex(8)  # 16 hex chars
    sig = _hmac_hex(key_bytes, f"ticket:v1:{nonce}:{exp}")
    return f"v1.{nonce}.{exp}.{sig}"


def verify_bootstrap_ticket(ticket: str, key_bytes: bytes, *, now: float | None = None) -> bool:
    """Verify short-lived mobile bootstrap ticket."""
    if not ticket or not key_bytes:
        return False
    m = _BOOTSTRAP_TICKET_RE.match(ticket.strip())
    if not m:
        return False
    nonce, exp_s, sig = m.group(1), m.group(2), m.group(3)
    try:
        exp = int(exp_s)
    except ValueError:
        return False
    ts = int(time.time() if now is None else now)
    if exp <= ts or exp > ts + BOOTSTRAP_TICKET_TTL_SEC + BOOTSTRAP_TICKET_MAX_SKEW_SEC:
        return False
    expected = _hmac_hex(key_bytes, f"ticket:v1:{nonce}:{exp}")
    return secrets.compare_digest(sig, expected)


class AuthRateLimiter:
    """Thread-safe sliding-window IP rate limiter with IPv6 /64 bucketing and non-evictable lockouts."""

    def __init__(
        self,
        *,
        max_fails: int = RATE_LIMIT_MAX_FAILS,
        window_sec: int = RATE_LIMIT_WINDOW_SEC,
        max_buckets: int = RATE_LIMIT_MAX_BUCKETS,
        global_max_fails: int = RATE_LIMIT_GLOBAL_MAX_FAILS,
    ) -> None:
        self._max_fails = max(1, int(max_fails))
        self._window_sec = max(1, int(window_sec))
        self._max_buckets = max(16, int(max_buckets))
        self._global_max_fails = max(self._max_fails, int(global_max_fails))
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}
        self._global_fails: deque[float] = deque()

    def _prune(self, dq: deque[float], cutoff: float) -> None:
        while dq and dq[0] <= cutoff:
            dq.popleft()

    def _evict_non_locked(self, cutoff: float) -> None:
        if len(self._buckets) < self._max_buckets:
            return
        # First drop empty/expired buckets
        dead = [k for k, dq in self._buckets.items() if (self._prune(dq, cutoff) or len(dq) == 0)]
        for k in dead:
            self._buckets.pop(k, None)
        if len(self._buckets) < self._max_buckets:
            return
        # Evict only non-locked buckets (oldest first); NEVER evict actively locked buckets
        candidates = sorted(
            ((dq[-1] if dq else 0.0, k) for k, dq in self._buckets.items() if len(dq) < self._max_fails)
        )
        for _ts, k in candidates:
            self._buckets.pop(k, None)
            if len(self._buckets) < self._max_buckets:
                break

    def check(self, client_ip: str, *, now: float | None = None) -> tuple[bool, int]:
        ts = time.monotonic() if now is None else float(now)
        cutoff = ts - self._window_sec
        bucket = normalize_client_ip_bucket(client_ip)
        with self._lock:
            self._prune(self._global_fails, cutoff)
            if len(self._global_fails) >= self._global_max_fails:
                retry = max(1, int(self._window_sec - (ts - self._global_fails[0])) + 1)
                return False, retry
            dq = self._buckets.get(bucket)
            if dq is None:
                return True, 0
            self._prune(dq, cutoff)
            if not dq:
                self._buckets.pop(bucket, None)
                return True, 0
            if len(dq) >= self._max_fails:
                retry = max(1, int(self._window_sec - (ts - dq[0])) + 1)
                return False, retry
            return True, 0

    def record_failure(self, client_ip: str, *, now: float | None = None) -> int:
        ts = time.monotonic() if now is None else float(now)
        cutoff = ts - self._window_sec
        bucket = normalize_client_ip_bucket(client_ip)
        with self._lock:
            self._prune(self._global_fails, cutoff)
            self._global_fails.append(ts)
            dq = self._buckets.get(bucket)
            if dq is None:
                self._evict_non_locked(cutoff)
                dq = deque()
                self._buckets[bucket] = dq
            self._prune(dq, cutoff)
            dq.append(ts)
            if len(dq) >= self._max_fails:
                return max(1, int(self._window_sec - (ts - dq[0])) + 1)
            return 0

    def record_success(self, client_ip: str) -> None:
        bucket = normalize_client_ip_bucket(client_ip)
        with self._lock:
            self._buckets.pop(bucket, None)


def _home_path_variants() -> list[str]:
    variants: list[str] = []
    seen: set[str] = set()
    try:
        homes = [pathlib.Path.home()]
        try:
            resolved = homes[0].resolve()
            if resolved != homes[0]:
                homes.append(resolved)
        except OSError:
            pass
    except Exception:
        return []
    for h in homes:
        for s in (str(h), h.as_posix()):
            s_clean = s.rstrip("/\\")
            if len(s_clean) >= 4 and s_clean not in seen:
                seen.add(s_clean)
                variants.append(s_clean)
    # Longest first so `/private/Users/x` matches before `/Users/x`
    variants.sort(key=len, reverse=True)
    return variants


def redact_remote_text(text: str, *, _variants: list[str] | None = None) -> str:
    """Redact local home directory paths (native + POSIX slash) and common secret tokens."""
    if not text:
        return text
    out = text
    variants = _home_path_variants() if _variants is None else _variants
    flags = re.IGNORECASE if os.name == "nt" else 0
    for v in variants:
        if v:
            out = re.sub(re.escape(v), "~", out, flags=flags)
    for pat, repl in _SECRET_REDACT_PATTERNS:
        out = pat.sub(repl, out)
    return out


def redact_remote_payload(obj: Any, *, _variants: list[str] | None = None) -> Any:
    """Recursively redact BOTH dict keys and string values for remote API responses."""
    variants = _home_path_variants() if _variants is None else _variants
    if isinstance(obj, str):
        return redact_remote_text(obj, _variants=variants)
    if isinstance(obj, list):
        return [redact_remote_payload(item, _variants=variants) for item in obj]
    if isinstance(obj, tuple):
        return [redact_remote_payload(item, _variants=variants) for item in obj]
    if isinstance(obj, dict):
        redacted: dict[Any, Any] = {}
        for k, v in obj.items():
            rk = redact_remote_text(k, _variants=variants) if isinstance(k, str) else k
            redacted[rk] = redact_remote_payload(v, _variants=variants)
        return redacted
    return obj


def build_mobile_bootstrap_url(
    *,
    listen_cfg: dict[str, Any],
    bound_port: int,
    key_bytes: bytes,
) -> str | None:
    """Build a bot-safe mobile bootstrap URL carrying a 300s HMAC ticket (never master key)."""
    if not key_bytes:
        return None
    ticket = mint_bootstrap_ticket(key_bytes)
    pub = listen_cfg.get("public_info")
    if isinstance(pub, dict) and pub.get("url"):
        return f"{pub['url']}/?ticket={ticket}"
    if listen_cfg.get("lan"):
        lan_ips = listen_cfg.get("lan_ips") or ()
        allow_hosts = listen_cfg.get("allow_hosts") or ()
        host = (allow_hosts[0] if allow_hosts else (lan_ips[0] if lan_ips else ""))
        if not host:
            return None
        scheme = "https" if listen_cfg.get("tls") else "http"
        host_disp = f"[{host}]" if ":" in host else host
        default_port = 443 if scheme == "https" else 80
        port_part = "" if int(bound_port) == default_port else f":{int(bound_port)}"
        return f"{scheme}://{host_disp}{port_part}/?ticket={ticket}"
    return None


def render_remote_login_html(*, csp_nonce: str, ticket: str = "", version: str = "") -> str:
    """Render a minimal, zero-dep, CSP-nonce-hardened remote Login Gate page (zero emojis)."""
    ver_safe = html.escape(version or "")
    ticket_json = json.dumps(str(ticket or ""), ensure_ascii=False).replace("</", "<\\/")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>agent-offload · Remote Sign In</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<style>
:root {{ color-scheme: dark; --bg:#131314; --card:#1b1c1f; --border:#2b2d33; --fg:#eae8e1; --muted:#9a9ca6; --accent:#c8102e; --accent-hi:#e31b3c; --err:#ff6b7a; }}
* {{ box-sizing: border-box; }}
body {{ margin:0; min-height:100dvh; display:flex; align-items:center; justify-content:center; padding:20px; background:var(--bg); color:var(--fg); font-family:ui-sans-serif,system-ui,-apple-system,sans-serif; }}
.gate {{ width:100%; max-width:380px; background:var(--card); border:1px solid var(--border); border-radius:14px; padding:28px 24px; box-shadow:0 18px 48px rgba(0,0,0,.45); }}
.brand {{ display:flex; align-items:center; gap:10px; margin-bottom:8px; }}
.badge {{ font-size:11px; padding:2px 8px; border-radius:999px; border:1px solid rgba(255,107,122,.35); color:var(--err); background:rgba(200,16,46,.12); }}
h1 {{ font-size:18px; margin:0 0 6px; font-weight:600; }}
p {{ font-size:13px; color:var(--muted); margin:0 0 18px; line-height:1.5; }}
label {{ display:block; font-size:12px; color:var(--muted); margin-bottom:6px; }}
input {{ width:100%; height:44px; padding:0 12px; border-radius:8px; border:1px solid var(--border); background:#111214; color:var(--fg); font-size:16px; margin-bottom:14px; }}
input:focus {{ outline:2px solid var(--accent); border-color:var(--accent); }}
button {{ width:100%; height:44px; border:0; border-radius:8px; background:var(--accent); color:#fff; font-size:14px; font-weight:600; cursor:pointer; }}
button:hover {{ background:var(--accent-hi); }}
button:disabled {{ opacity:.6; cursor:not-allowed; }}
.msg {{ font-size:12px; margin-top:12px; min-height:18px; color:var(--err); }}
.hint {{ margin-top:14px; font-size:11px; color:var(--muted); line-height:1.5; border-top:1px solid var(--border); padding-top:12px; }}
</style>
</head>
<body>
<main class="gate">
  <div class="brand">
    <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>
    <strong>agent-offload</strong>
    <span class="badge">Remote · Guarded</span>
  </div>
  <h1 id="gateTitle">Remote Access Sign In</h1>
  <p id="gateDesc">Enter your Web Key (or open a fresh mobile link from localhost) to view metrics and run remote-safe controls.</p>
  <form id="loginForm" autocomplete="off">
    <label for="keyInput" id="keyLabel">Web Key</label>
    <input id="keyInput" type="password" placeholder="AGENT_OFFLOAD_WEB_KEY" required minlength="16" autocomplete="off">
    <button type="submit" id="submitBtn">Sign In</button>
    <div class="msg" id="errMsg" role="alert"></div>
  </form>
  <div class="hint" id="gateHint">High-risk host, backend, policy, and security controls stay locked to localhost (127.0.0.1). {ver_safe}</div>
</main>
<script nonce="{csp_nonce}">
(function(){{
  const BOOT_TICKET = {ticket_json};
  const isZh = (navigator.language || '').toLowerCase().startsWith('zh');
  if (isZh) {{
    document.getElementById('gateTitle').textContent = '远程安全访问登录';
    document.getElementById('gateDesc').textContent = '输入高熵 Web Key（或从本机打开最新移动端直连链接）进入远程受限控制台。';
    document.getElementById('keyLabel').textContent = '访问密钥 (Web Key)';
    document.getElementById('submitBtn').textContent = '验证并进入';
    document.getElementById('gateHint').textContent = '高风险主机/后端/护栏策略与安全开关仅限本机 (127.0.0.1) 修改。{ver_safe}';
  }}
  const form = document.getElementById('loginForm');
  const inp = document.getElementById('keyInput');
  const btn = document.getElementById('submitBtn');
  const msg = document.getElementById('errMsg');
  async function doLogin(payload) {{
    btn.disabled = true;
    msg.textContent = '';
    try {{
      const r = await fetch('/api/auth/login', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify(payload),
        credentials: 'same-origin'
      }});
      const j = await r.json().catch(() => ({{}}));
      if (r.ok && j.ok) {{
        window.location.replace('/');
        return;
      }}
      if (r.status === 429) {{
        msg.textContent = isZh
          ? ('尝试过多，请在 ' + (j.retry_after_sec || 60) + ' 秒后重试。')
          : ('Too many failed attempts. Retry in ' + (j.retry_after_sec || 60) + 's.');
      }} else {{
        msg.textContent = isZh ? '密钥或一次性链接无效 / 已过期。' : 'Invalid or expired key / bootstrap ticket.';
      }}
    }} catch (e) {{
      msg.textContent = isZh ? '网络请求失败，请检查连接。' : 'Network error. Please retry.';
    }} finally {{
      btn.disabled = false;
    }}
  }}
  form.addEventListener('submit', function(ev) {{
    ev.preventDefault();
    const val = (inp.value || '').trim();
    if (!val) return;
    doLogin({{ key: val }});
  }});
  if (BOOT_TICKET) {{
    try {{ window.history.replaceState(null, '', '/'); }} catch (_e) {{}}
    doLogin({{ ticket: BOOT_TICKET }});
  }}
}})();
</script>
</body>
</html>"""
