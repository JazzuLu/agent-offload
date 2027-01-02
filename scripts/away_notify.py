#!/usr/bin/env python3
"""Pure-stdlib leaf webhook notifier for Away Mode job transitions (Issue #344).

Layering contract:
- Strict leaf module: imports ONLY stdlib + ``job_store`` (NEVER ``runner``,
  ``jobs``, ``ui``, ``mcp_server``, or ``offload``).
- Never transmits secrets, ``checkpoint_token``, or raw ``request`` payloads:
  only sanitized ``job_store.public_view`` metadata is emitted.
"""

from __future__ import annotations

import ipaddress
import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import job_store

VALID_NOTIFY_EVENTS = frozenset({"needs_input", "completed", "failed"})
MAX_RESPONSE_BYTES = 64 * 1024
_TAILSCALE_CGNAT = ipaddress.ip_network("100.64.0.0/10")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise urllib.error.HTTPError(req.full_url, code, f"Redirect refused ({code})", headers, fp)


def _unwrap_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        ip = ipaddress.ip_address(host.strip().strip("[]"))
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_forbidden_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_loopback: bool) -> bool:
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return True
    if ip.is_loopback:
        return not allow_loopback
    is_cgnat = isinstance(ip, ipaddress.IPv4Address) and ip in _TAILSCALE_CGNAT
    if ip.is_private or is_cgnat or not ip.is_global:
        return True
    return False


def validate_notify_webhook_url(raw: str) -> str:
    """Validate Away Mode notification webhook URL (public ``https://`` or loopback ``http://``)."""
    val = (raw or "").strip()
    if not val or any(ch in val for ch in ("\r", "\n", "\t", " ")):
        raise ValueError("Invalid notification webhook URL")
    parsed = urllib.parse.urlparse(val)
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Notification webhook URL must not contain embedded credentials")
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise ValueError("Notification webhook URL missing hostname")
    literal = _unwrap_ip(host)
    if scheme == "https":
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            raise ValueError("Notification HTTPS webhook must target a public host")
        if literal is not None and _is_forbidden_ip(literal, allow_loopback=False):
            raise ValueError(f"Notification webhook refused forbidden IP ({literal})")
        return val
    if scheme == "http" and host in ("127.0.0.1", "::1", "localhost"):
        return val
    raise ValueError("Notification webhook URL must use https:// (or loopback http:// for local tests)")


def _check_resolved_host(host: str, *, allow_loopback: bool) -> None:
    literal = _unwrap_ip(host)
    if literal is not None:
        ips = [literal]
    else:
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValueError(f"Notification webhook DNS resolution failed: {exc}") from None
        ips = [ip for info in infos if (ip := _unwrap_ip(info[4][0])) is not None]
    if not ips:
        raise ValueError("Notification webhook resolved to no IP addresses")
    for ip in ips:
        if _is_forbidden_ip(ip, allow_loopback=allow_loopback):
            raise ValueError(f"Notification webhook blocked resolved IP ({ip})")


def build_notification_payload(event: str, job_record: dict[str, Any]) -> dict[str, Any]:
    """Build a strictly secret-free webhook payload from a job record."""
    pub = job_store.public_view(job_record)
    payload: dict[str, Any] = {
        "event": event,
        "job_id": pub.get("job_id"),
        "status": pub.get("status"),
        "scene": pub.get("scene"),
        "backend": pub.get("backend"),
        "created_at": pub.get("created_at"),
        "finished_at": pub.get("finished_at"),
        "error": pub.get("error"),
        "timestamp": job_store.now_iso(),
    }
    if pub.get("input_request") is not None:
        payload["input_request"] = pub["input_request"]
    if pub.get("remote_session_id") is not None:
        payload["remote_session_id"] = pub["remote_session_id"]
    return payload


def notify_job_event(
    event: str,
    job_record: dict[str, Any],
    *,
    webhook_url: str | None = None,
    webhook_token: str | None = None,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """Best-effort stdlib webhook notification for ``needs_input`` / ``completed`` / ``failed``."""
    ev = str(event or "").strip().lower()
    if ev not in VALID_NOTIFY_EVENTS:
        return {"sent": False, "reason": "unsupported_event"}

    raw_url = webhook_url if webhook_url is not None else os.environ.get("AGENT_OFFLOAD_AWAY_WEBHOOK_URL", "")
    if not str(raw_url or "").strip():
        return {"sent": False, "reason": "unconfigured"}

    try:
        url = validate_notify_webhook_url(str(raw_url))
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        allow_loopback = parsed.scheme == "http" and host in ("127.0.0.1", "::1", "localhost")
        _check_resolved_host(host, allow_loopback=allow_loopback)
    except ValueError as exc:
        return {"sent": False, "reason": "blocked", "error": str(exc)}

    token = webhook_token if webhook_token is not None else os.environ.get("AGENT_OFFLOAD_AWAY_WEBHOOK_TOKEN", "")
    body = json.dumps(build_notification_payload(ev, job_record), ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "User-Agent": "agent-offload-away-notify/2.0",
    }
    if str(token or "").strip():
        headers["Authorization"] = f"Bearer {str(token).strip()}"

    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(req, timeout=max(0.5, float(timeout_s))) as resp:
            _ = resp.read(MAX_RESPONSE_BYTES)
            return {"sent": True, "http_status": int(resp.status)}
    except urllib.error.HTTPError as exc:
        return {"sent": False, "reason": "http_error", "http_status": int(exc.code)}
    except Exception as exc:
        return {"sent": False, "reason": "network_error", "error": str(exc)}
