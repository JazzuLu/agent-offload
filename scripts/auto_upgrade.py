#!/usr/bin/env python3
r"""Zero-dependency, fail-open background auto-upgrade engine for agent-offload (#128).

Strict leaf module invariants (enforced by tests/test_architecture.py):
- Only Python stdlib + sibling leaf modules ``platform_io``, ``plugin_registry``, and ``update_check``.
- NEVER imported by ``scripts/pre_tool_guard.py`` (PreToolUse hot path excluded).
- NEVER runs on hot paths: executed exclusively in a detached one-shot child
  process (spawned via ``platform_io.spawn_detached_worker``) or synchronously
  via explicit ``offload.py update --apply``.
- Serialized by non-blocking cross-process lock ``auto_upgrade.lock``
  (``platform_io.try_file_lock``) with skip/error cooldown persisted in
  ``auto_upgrade.json`` (mode ``0o600``).
- Install-mode aware & atomic safety:
  1. Git checkout (``.git`` directory, clean working tree, attached to default
     branch tracking ``origin``): runs ``git pull --ff-only`` with
     ``GIT_TERMINAL_PROMPT=0`` and skips silently on dirty/feature/detached/worktree.
  2. Standalone / symlinked release install: downloads ``SHA256SUMS.txt`` and
     ``agent-offload-vX.Y.Z.tar.gz`` over HTTPS-only SSRF/DNS-hardened transport,
     verifies ``hmac.compare_digest`` SHA-256, extracts with zip-bomb/link/traversal/
     case-collision defenses into a sibling staging dir, verifies ``plugin.json``
     version & core script syntax, swaps atomically, and rolls back cleanly on
     any failure.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import hmac
import http.client
import io
import ipaddress
import json
import os
import pathlib
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import platform_io  # noqa: E402
import plugin_registry  # noqa: E402
import update_check  # noqa: E402

RELEASE_DOWNLOAD_BASE = "https://github.com/JazzuLu/agent-offload/releases/download"
REQUIRED_SENTINEL_FILES = (
    "plugin.json",
    "scripts/offload.py",
    "scripts/update_check.py",
    "scripts/platform_io.py",
)

# Safety caps for release tarball downloads & extraction
MAX_SHA256SUMS_BYTES = 256 * 1024  # 256 KiB
MAX_RELEASE_ARCHIVE_BYTES = 16 * 1024 * 1024  # 16 MiB compressed
MAX_RELEASE_UNCOMPRESSED_BYTES = 64 * 1024 * 1024  # 64 MiB uncompressed
MAX_RELEASE_FILES = 2500

# Backoff / cooldown timings (seconds)
SKIP_COOLDOWN_SEC = 6 * 3600
ERROR_BASE_BACKOFF_SEC = 3600
ERROR_MAX_BACKOFF_SEC = 12 * 3600
STALE_ARTIFACT_TTL_SEC = 24 * 3600

GIT_TIMEOUT_SEC = 30.0
HTTP_DOWNLOAD_TIMEOUT_SEC = 20.0

_SHA256SUM_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(\S+)$")
_FAKE_IP_TUN_NET = ipaddress.ip_network("198.18.0.0/15")  # RFC 2544 Clash/Surge/Mihomo TUN pool
_DNS_REFLECTION_SUFFIXES = (".local", ".internal", ".nip.io", ".sslip.io", ".xip.io", ".localtest.me")
_ALLOWED_RELEASE_HOSTS = frozenset({
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "codeload.github.com",
    "github-releases.githubusercontent.com",
})


class AutoUpgradeError(RuntimeError):
    """Structured fail-open error carrying a static reason code (no untrusted remote text)."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail or reason


# ---------------------------------------------------------------------------
# HTTPS / SSRF / DNS Hardened Download Helpers
# ---------------------------------------------------------------------------


def _assert_public_ip(raw_ip: str, target_url: str, *, allow_fake_ip_tun: bool = False) -> None:
    ip_obj = ipaddress.ip_address(raw_ip.strip("[]"))
    mapped = getattr(ip_obj, "ipv4_mapped", None)
    if mapped is not None:
        ip_obj = mapped
    if allow_fake_ip_tun and isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _FAKE_IP_TUN_NET:
        return
    if (
        not ip_obj.is_global
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
    ):
        raise AutoUpgradeError("unsafe_url", f"Non-public IP address rejected for {target_url!r}")


def _validate_download_url(
    target_url: str,
    *,
    allow_insecure_url: bool = False,
    enforce_github_host: bool = True,
) -> None:
    parsed = urllib.parse.urlparse(target_url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.username or parsed.password:
        raise AutoUpgradeError("unsafe_url", "Embedded credentials in download URL are forbidden")
    if allow_insecure_url:
        if parsed.scheme not in ("http", "https") or not host:
            raise AutoUpgradeError("unsafe_url", "Invalid download URL")
        return
    if parsed.scheme != "https" or not host:
        raise AutoUpgradeError("unsafe_url", "Download URL must use https://")
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host.endswith(_DNS_REFLECTION_SUFFIXES):
        raise AutoUpgradeError("unsafe_url", "Loopback or local reflection host rejected")
    if host.isdigit() or (host.startswith("0x") and all(c in "0123456789abcdef" for c in host[2:])):
        raise AutoUpgradeError("unsafe_url", "Numeric IP literal host rejected")
    if enforce_github_host and host not in _ALLOWED_RELEASE_HOSTS:
        raise AutoUpgradeError("unsafe_url", f"Unexpected release download host: {host!r}")
    try:
        _assert_public_ip(host, target_url, allow_fake_ip_tun=False)
        return
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise AutoUpgradeError("network_error", f"DNS resolution failed for {host!r}") from exc
    if not infos:
        raise AutoUpgradeError("network_error", f"No DNS records resolved for {host!r}")
    for info in infos:
        sockaddr = info[4]
        if sockaddr and isinstance(sockaddr[0], str):
            try:
                _assert_public_ip(sockaddr[0], target_url, allow_fake_ip_tun=True)
            except ValueError:
                continue


class _PinnedPeerHTTPSConnection(http.client.HTTPSConnection):
    """Verify the actual connected peer socket IP before sending any HTTP request bytes."""

    def connect(self) -> None:
        super().connect()
        try:
            peer = self.sock.getpeername() if self.sock is not None else None
            peer_ip = peer[0] if isinstance(peer, tuple) and peer else None
            if not isinstance(peer_ip, str):
                raise AutoUpgradeError("unsafe_url", "Could not inspect connected peer IP")
            _assert_public_ip(peer_ip, f"https://{self.host}", allow_fake_ip_tun=True)
        except Exception:
            self.close()
            raise


class _SafeHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(_PinnedPeerHTTPSConnection, req, context=self._context)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, *, allow_insecure_url: bool = False, enforce_github_host: bool = True) -> None:
        self._allow_insecure = allow_insecure_url
        self._enforce_github_host = enforce_github_host

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        resolved = urllib.parse.urljoin(str(req.full_url) if req is not None else "", str(newurl))
        _validate_download_url(
            resolved,
            allow_insecure_url=self._allow_insecure,
            enforce_github_host=self._enforce_github_host,
        )
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _download_bytes(
    url: str,
    *,
    max_bytes: int,
    timeout: float = HTTP_DOWNLOAD_TIMEOUT_SEC,
    allow_insecure_url: bool = False,
    enforce_github_host: bool = True,
) -> bytes:
    _validate_download_url(
        url,
        allow_insecure_url=allow_insecure_url,
        enforce_github_host=enforce_github_host,
    )
    handlers: list[Any] = [
        _SafeRedirectHandler(
            allow_insecure_url=allow_insecure_url,
            enforce_github_host=enforce_github_host,
        )
    ]
    if not allow_insecure_url:
        handlers.append(_SafeHTTPSHandler())
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "agent-offload-auto-upgrade"},
        method="GET",
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            if status != 200:
                raise AutoUpgradeError("download_http_error", f"HTTP {status}")
            chunks: list[bytes] = []
            total = 0
            while True:
                buf = resp.read(65536)
                if not buf:
                    break
                total += len(buf)
                if total > max_bytes:
                    raise AutoUpgradeError("download_too_large", f"Response exceeded {max_bytes} bytes")
                chunks.append(buf)
            return b"".join(chunks)
    except AutoUpgradeError:
        raise
    except urllib.error.HTTPError as exc:
        try:
            exc.close()
        except Exception:
            pass
        raise AutoUpgradeError(f"download_http_{exc.code}", f"HTTP {exc.code}") from exc
    except Exception as exc:
        raise AutoUpgradeError("network_error", type(exc).__name__) from exc


# ---------------------------------------------------------------------------
# SHA256SUMS.txt Verification & Safe Tarball Extraction
# ---------------------------------------------------------------------------


def parse_sha256sums(raw_text: str, expected_filename: str) -> str:
    """Extract the 64-hex SHA-256 digest for ``expected_filename`` from GNU ``SHA256SUMS.txt``."""
    matches: list[str] = []
    for line in raw_text.splitlines():
        s = line.strip()
        if not s:
            continue
        m = _SHA256SUM_LINE_RE.match(s)
        if not m:
            continue
        digest = m.group(1).lower()
        fname = m.group(2)
        if fname.startswith("./"):
            fname = fname[2:]
        if fname == expected_filename:
            matches.append(digest)
    if len(matches) != 1:
        raise AutoUpgradeError("sha256sums_missing", f"Expected unique checksum entry for {expected_filename}")
    return matches[0]


def extract_verified_release_tarball(
    raw_bytes: bytes,
    dest_dir: pathlib.Path,
    *,
    expected_sha256: str,
) -> pathlib.Path:
    """Verify SHA-256 and safely unpack a release ``.tar.gz`` into ``dest_dir``."""
    if len(raw_bytes) > MAX_RELEASE_ARCHIVE_BYTES:
        raise AutoUpgradeError("archive_too_large", f"Archive exceeds {MAX_RELEASE_ARCHIVE_BYTES} bytes")
    actual_sha = hashlib.sha256(raw_bytes).hexdigest().lower()
    if not hmac.compare_digest(actual_sha, expected_sha256.lower()):
        raise AutoUpgradeError("sha256_mismatch", "Release archive SHA-256 mismatch")

    dest = dest_dir.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    file_count = 0
    total_bytes = 0
    extracted: list[tuple[list[str], bytes, int]] = []

    try:
        with tarfile.open(fileobj=io.BytesIO(raw_bytes), mode="r:gz") as tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk():
                    raise AutoUpgradeError("archive_unsafe_link", f"Link entry forbidden: {member.name!r}")
                if member.isdir():
                    continue
                if not member.isfile():
                    raise AutoUpgradeError("archive_unsafe_entry", f"Non-regular entry forbidden: {member.name!r}")
                norm = member.name.replace("\\", "/")
                if norm.startswith("/") or "\x00" in norm:
                    raise AutoUpgradeError("archive_unsafe_path", f"Unsafe path: {member.name!r}")
                parts = [p for p in norm.split("/") if p not in ("", ".")]
                if not parts or any(p == ".." or ":" in p for p in parts):
                    raise AutoUpgradeError("archive_unsafe_path", f"Traversal/drive segment: {member.name!r}")
                file_count += 1
                if file_count > MAX_RELEASE_FILES:
                    raise AutoUpgradeError("archive_too_many_files", f"Exceeded {MAX_RELEASE_FILES} files")
                if member.size < 0 or total_bytes + member.size > MAX_RELEASE_UNCOMPRESSED_BYTES:
                    raise AutoUpgradeError("archive_uncompressed_limit", "Uncompressed size cap exceeded")
                fh = tf.extractfile(member)
                if fh is None:
                    raise AutoUpgradeError("archive_read_error", f"Unreadable member: {member.name!r}")
                data = fh.read(MAX_RELEASE_UNCOMPRESSED_BYTES - total_bytes + 1)
                total_bytes += len(data)
                if total_bytes > MAX_RELEASE_UNCOMPRESSED_BYTES:
                    raise AutoUpgradeError("archive_uncompressed_limit", "Uncompressed size cap exceeded")
                mode = 0o755 if (member.mode & 0o111) else 0o644
                extracted.append((parts, data, mode))
    except AutoUpgradeError:
        raise
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise AutoUpgradeError("archive_corrupt", type(exc).__name__) from exc

    if not extracted:
        raise AutoUpgradeError("archive_empty", "Release archive is empty")

    # Flatten a single common top-level directory (e.g. agent-offload-v2.3.0/...)
    top_segments = {parts[0] for parts, _, _ in extracted}
    strip_prefix = len(top_segments) == 1 and all(len(parts) >= 2 for parts, _, _ in extracted)

    rel_entries: list[tuple[list[str], bytes, int]] = []
    seen_files_lower: set[str] = set()
    dir_prefixes_lower: set[str] = set()
    for parts, data, mode in extracted:
        rel_parts = parts[1:] if strip_prefix else parts
        rel_key = "/".join(rel_parts).lower()
        if rel_key in seen_files_lower:
            raise AutoUpgradeError("archive_path_collision", f"Duplicate/case-colliding file: {rel_key}")
        seen_files_lower.add(rel_key)
        for idx in range(1, len(rel_parts)):
            dir_prefixes_lower.add("/".join(rel_parts[:idx]).lower())
        rel_entries.append((rel_parts, data, mode))

    if seen_files_lower & dir_prefixes_lower:
        raise AutoUpgradeError("archive_path_collision", "File/directory prefix collision in archive")

    try:
        for rel_parts, data, mode in rel_entries:
            out_path = (dest.joinpath(*rel_parts)).resolve()
            try:
                out_path.relative_to(dest)
            except ValueError as exc:
                raise AutoUpgradeError("archive_unsafe_path", "Resolved path escapes destination") from exc
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(data)
            if not platform_io.is_windows():
                try:
                    os.chmod(out_path, mode)
                except OSError:
                    pass
    except AutoUpgradeError:
        raise
    except OSError as exc:
        raise AutoUpgradeError("archive_extract_io", type(exc).__name__) from exc

    return dest


def verify_staged_installation(stage_dir: pathlib.Path, expected_version: str) -> None:
    """Verify required sentinel files, exact plugin.json SemVer, and core Python syntax."""
    for rel in REQUIRED_SENTINEL_FILES:
        if not (stage_dir / rel).is_file():
            raise AutoUpgradeError("stage_missing_sentinel", f"Missing required file: {rel}")
    staged_ver = update_check.read_disk_plugin_version(stage_dir)
    if staged_ver != update_check.normalize_semver(expected_version):
        raise AutoUpgradeError(
            "stage_version_mismatch",
            f"Staged plugin.json version {staged_ver!r} != expected {expected_version!r}",
        )
    for rel in ("scripts/offload.py", "scripts/update_check.py", "scripts/platform_io.py"):
        src = (stage_dir / rel).read_text(encoding="utf-8")
        try:
            ast.parse(src, filename=rel)
        except SyntaxError as exc:
            raise AutoUpgradeError("stage_syntax_error", f"Syntax error in {rel}") from exc


# ---------------------------------------------------------------------------
# Git Checkout Upgrade Path (Strict Clean Default-Branch FF-Only)
# ---------------------------------------------------------------------------


def _run_git(
    repo: pathlib.Path,
    args: list[str],
    *,
    timeout: float = GIT_TIMEOUT_SEC,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=timeout,
    )


def _detect_default_branch(repo: pathlib.Path) -> set[str]:
    """Return acceptable default branch name(s) for ``origin``."""
    try:
        p = _run_git(repo, ["symbolic-ref", "-q", "refs/remotes/origin/HEAD"], timeout=5.0)
        if p.returncode == 0:
            ref = p.stdout.strip()
            prefix = "refs/remotes/origin/"
            if ref.startswith(prefix) and len(ref) > len(prefix):
                return {ref[len(prefix):]}
    except Exception:
        pass
    return {"main", "master"}


def _upgrade_git_checkout(
    launch_root: pathlib.Path,
    *,
    from_version: str,
    timeout: float = GIT_TIMEOUT_SEC,
) -> tuple[str, str, str | None]:
    """Attempt clean default-branch ``git pull --ff-only``.

    Returns ``(status, reason, new_version_or_none)`` where status is
    ``"upgraded"`` | ``"noop"`` | ``"skipped"`` | ``"failed"``.
    """
    try:
        resolved = launch_root.resolve()
    except OSError:
        return "failed", "invalid_launch_root", None

    dot_git = resolved / ".git"
    if not dot_git.is_dir():
        # Linked git worktrees use a `.git` file pointing to gitdir — never auto-pull worktrees.
        return "skipped", "linked_worktree", None

    try:
        # 1) Must be on an attached branch (not detached HEAD)
        br = _run_git(resolved, ["symbolic-ref", "-q", "--short", "HEAD"], timeout=5.0)
        if br.returncode != 0 or not br.stdout.strip():
            return "skipped", "detached_head", None
        branch = br.stdout.strip()

        # 2) Must be on default branch
        default_branches = _detect_default_branch(resolved)
        if branch not in default_branches:
            return "skipped", "non_default_branch", None

        # 3) Must have an upstream tracking branch on origin
        up = _run_git(resolved, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], timeout=5.0)
        if up.returncode != 0 or not up.stdout.strip().startswith("origin/"):
            return "skipped", "no_origin_upstream", None

        # 4) Must have no local unpushed commits ahead of upstream (prevents rebase/diverge surprises)
        ahead = _run_git(resolved, ["rev-list", "--count", "@{u}..HEAD"], timeout=5.0)
        if ahead.returncode != 0:
            return "failed", "git_status_error", None
        try:
            ahead_count = int((ahead.stdout or "0").strip())
        except ValueError:
            return "failed", "git_status_error", None
        if ahead_count > 0:
            return "skipped", "local_commits_ahead", None

        # 5) Working tree must be completely clean (no modified, staged, or untracked files)
        st = _run_git(resolved, ["status", "--porcelain", "--untracked-files=normal"], timeout=10.0)
        if st.returncode != 0:
            return "failed", "git_status_error", None
        if st.stdout.strip():
            return "skipped", "dirty_git_tree", None

        # 6) Fast-forward pull only, disabling rebase & git hooks (cross-platform empty hooksPath)
        with tempfile.TemporaryDirectory(prefix="ao-empty-hooks-") as empty_hooks:
            pull = _run_git(
                resolved,
                [
                    "-c",
                    "pull.rebase=false",
                    "-c",
                    f"core.hooksPath={empty_hooks}",
                    "pull",
                    "--ff-only",
                ],
                timeout=timeout,
            )
        if pull.returncode != 0:
            return "failed", "git_pull_failed", None
    except FileNotFoundError:
        return "skipped", "git_not_installed", None
    except subprocess.TimeoutExpired:
        return "failed", "git_timeout", None
    except Exception:
        return "failed", "git_error", None

    new_ver = update_check.read_disk_plugin_version(launch_root)
    if new_ver and update_check.is_newer(new_ver, from_version):
        return "upgraded", "ok", new_ver
    return "noop", "already_at_remote_head", new_ver


# ---------------------------------------------------------------------------
# Standalone / Symlink Release Tarball Swap + Rollback
# ---------------------------------------------------------------------------


def _rename_with_retry(src: pathlib.Path, dst: pathlib.Path) -> None:
    """Rename directory/symlink with Windows transient AV/reader retry."""
    delay = 0.02
    for attempt in range(8):
        try:
            os.rename(src, dst)
            return
        except OSError as exc:
            winerr = getattr(exc, "winerror", None)
            transient = isinstance(exc, PermissionError) or winerr in (5, 32, 33)
            if attempt + 1 >= 8 or not transient:
                raise
            time.sleep(delay)
            delay = min(0.25, delay * 2.0)


def _sweep_stale_artifacts(parent: pathlib.Path, *, now: float) -> None:
    """Best-effort cleanup of abandoned ``.ao-*`` staging/backup/link dirs older than 24h."""
    prefixes = (".ao-stage-", ".ao-backup-", ".ao-link-", ".ao-rollback-", ".ao-failed-")
    try:
        for entry in parent.iterdir():
            name = entry.name
            if not name.startswith(prefixes):
                continue
            try:
                st = entry.lstat()
                if (now - st.st_mtime) < STALE_ARTIFACT_TTL_SEC:
                    continue
                if entry.is_symlink() or entry.is_file():
                    entry.unlink()
                elif entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
            except OSError:
                continue
    except OSError:
        pass


def _recover_interrupted_backup(launch_root: pathlib.Path) -> bool:
    """Self-heal an interrupted directory swap if ``launch_root`` is missing and a unique backup exists."""
    if launch_root.exists() or launch_root.is_symlink():
        return False
    parent = launch_root.parent
    if not parent.is_dir():
        return False
    candidates: list[pathlib.Path] = []
    try:
        for entry in parent.iterdir():
            if not entry.name.startswith(".ao-backup-") or entry.is_symlink() or not entry.is_dir():
                continue
            if (entry / "plugin.json").is_file() and (entry / "scripts" / "offload.py").is_file():
                candidates.append(entry)
    except OSError:
        return False
    if len(candidates) != 1:
        return False
    try:
        _rename_with_retry(candidates[0], launch_root)
        return True
    except OSError:
        return False


def _is_safe_install_target(launch_root: pathlib.Path) -> bool:
    """Verify ``launch_root`` is a legitimate AO installation directory (never / or $HOME)."""
    try:
        resolved = launch_root.resolve()
        home = pathlib.Path.home().resolve()
    except OSError:
        return False
    if resolved == home or len(resolved.parts) <= 2:
        return False
    if not (launch_root / "plugin.json").is_file():
        return False
    if not (launch_root / "scripts" / "offload.py").is_file():
        return False
    return True


def _norm_link_target(target: str) -> str:
    if platform_io.is_windows():
        s = target[4:] if target.startswith("\\\\?\\") else target
        return os.path.normcase(os.path.normpath(s))
    return target


def _replace_symlink(new_link: pathlib.Path, dst_link: pathlib.Path) -> None:
    """Replace ``dst_link`` with ``new_link`` (atomic rename on POSIX; backup-rename swap on Windows)."""
    if not platform_io.is_windows():
        platform_io.atomic_replace(new_link, dst_link)
        return
    backup_link = dst_link.parent / f".ao-link-bak-{secrets.token_hex(4)}"
    moved_old = False
    try:
        if dst_link.is_symlink() or dst_link.exists():
            _rename_with_retry(dst_link, backup_link)
            moved_old = True
        _rename_with_retry(new_link, dst_link)
    except Exception:
        if moved_old and not dst_link.is_symlink() and not dst_link.exists():
            try:
                _rename_with_retry(backup_link, dst_link)
            except OSError:
                pass
        raise
    if moved_old:
        try:
            backup_link.unlink()
        except OSError:
            pass


def _swap_symlink_install(
    launch_root: pathlib.Path,
    stage_dir: pathlib.Path,
    *,
    target_version: str,
) -> None:
    """Atomically switch a symlink install to ``stage_dir`` with rollback on error."""
    old_target = os.readlink(launch_root)
    norm_old = _norm_link_target(old_target)
    parent = launch_root.parent
    nonce = secrets.token_hex(4)
    # Place materialized version directory next to resolved old target (same filesystem)
    try:
        resolved_old = launch_root.resolve()
        releases_parent = resolved_old.parent
    except OSError:
        releases_parent = parent
    final_dir = releases_parent / f"agent-offload-v{target_version}"
    if final_dir.exists():
        final_dir = releases_parent / f"agent-offload-v{target_version}-{nonce}"

    moved_final = False
    tmp_link = parent / f".ao-link-{nonce}"
    try:
        _rename_with_retry(stage_dir, final_dir)
        moved_final = True
        os.symlink(str(final_dir), str(tmp_link), target_is_directory=True)
        _replace_symlink(tmp_link, launch_root)
        verify_staged_installation(launch_root, target_version)
    except Exception as exc:
        # Roll back symlink to original target if it changed; NEVER delete final_dir
        # if launch_root still points to it (would leave a dangling live symlink).
        try:
            if tmp_link.is_symlink() or tmp_link.exists():
                tmp_link.unlink()
        except OSError:
            pass
        rollback_ok = False
        try:
            cur_target = os.readlink(launch_root) if launch_root.is_symlink() else None
            if cur_target is not None and _norm_link_target(cur_target) == norm_old:
                rollback_ok = True
            else:
                rollback_link = parent / f".ao-rollback-{secrets.token_hex(4)}"
                os.symlink(old_target, str(rollback_link), target_is_directory=True)
                _replace_symlink(rollback_link, launch_root)
                after_target = os.readlink(launch_root) if launch_root.is_symlink() else None
                rollback_ok = after_target is not None and _norm_link_target(after_target) == norm_old
        except OSError:
            rollback_ok = False
        if moved_final and rollback_ok:
            shutil.rmtree(final_dir, ignore_errors=True)
        if not rollback_ok:
            raise AutoUpgradeError("rollback_incomplete", "Symlink rollback failed; kept staged directory intact") from exc
        if isinstance(exc, AutoUpgradeError):
            raise
        raise AutoUpgradeError("symlink_swap_failed", type(exc).__name__) from exc


def _swap_directory_install(
    launch_root: pathlib.Path,
    stage_dir: pathlib.Path,
    *,
    from_version: str,
    target_version: str,
) -> None:
    """Swap ``stage_dir`` into ``launch_root`` via backup rename, rolling back cleanly on any failure."""
    parent = launch_root.parent
    nonce = secrets.token_hex(4)
    backup_dir = parent / f".ao-backup-v{from_version}-{nonce}"
    moved_to_backup = False
    moved_stage_in = False
    try:
        _rename_with_retry(launch_root, backup_dir)
        moved_to_backup = True
        _rename_with_retry(stage_dir, launch_root)
        moved_stage_in = True
        verify_staged_installation(launch_root, target_version)
    except Exception as exc:
        if moved_stage_in:
            failed_dir = parent / f".ao-failed-{secrets.token_hex(4)}"
            try:
                _rename_with_retry(launch_root, failed_dir)
                shutil.rmtree(failed_dir, ignore_errors=True)
            except OSError:
                pass
        if moved_to_backup and not launch_root.exists():
            try:
                _rename_with_retry(backup_dir, launch_root)
            except OSError:
                pass
        if isinstance(exc, AutoUpgradeError):
            raise
        raise AutoUpgradeError("directory_swap_failed", type(exc).__name__) from exc

    # Best-effort remove backup (Windows may retain open handle until old process exits)
    shutil.rmtree(backup_dir, ignore_errors=True)


def _upgrade_tarball_install(
    launch_root: pathlib.Path,
    *,
    from_version: str,
    target_version: str,
    now: float,
    download_base_url: str = RELEASE_DOWNLOAD_BASE,
    timeout: float = HTTP_DOWNLOAD_TIMEOUT_SEC,
    allow_insecure_url: bool = False,
) -> tuple[str, str, str | None]:
    if not _is_safe_install_target(launch_root):
        return "skipped", "unsafe_install_root", None

    is_symlink = launch_root.is_symlink()
    stage_parent = launch_root.resolve().parent if is_symlink else launch_root.parent
    if not os.access(str(stage_parent), os.W_OK):
        return "failed", "permission_denied", None
    if is_symlink and not os.access(str(launch_root.parent), os.W_OK):
        return "failed", "permission_denied", None

    _sweep_stale_artifacts(stage_parent, now=now)
    if is_symlink and launch_root.parent != stage_parent:
        _sweep_stale_artifacts(launch_root.parent, now=now)

    archive_name = f"agent-offload-v{target_version}.tar.gz"
    base = download_base_url.rstrip("/")
    sums_url = f"{base}/v{target_version}/SHA256SUMS.txt"
    archive_url = f"{base}/v{target_version}/{archive_name}"
    enforce_gh = (base == RELEASE_DOWNLOAD_BASE)

    stage_dir = stage_parent / f".ao-stage-v{target_version}-{secrets.token_hex(4)}"
    try:
        sums_bytes = _download_bytes(
            sums_url,
            max_bytes=MAX_SHA256SUMS_BYTES,
            timeout=timeout,
            allow_insecure_url=allow_insecure_url,
            enforce_github_host=enforce_gh,
        )
        expected_sha = parse_sha256sums(sums_bytes.decode("utf-8", errors="strict"), archive_name)
        archive_bytes = _download_bytes(
            archive_url,
            max_bytes=MAX_RELEASE_ARCHIVE_BYTES,
            timeout=timeout,
            allow_insecure_url=allow_insecure_url,
            enforce_github_host=enforce_gh,
        )
        extract_verified_release_tarball(archive_bytes, stage_dir, expected_sha256=expected_sha)
        verify_staged_installation(stage_dir, target_version)

        if is_symlink:
            _swap_symlink_install(launch_root, stage_dir, target_version=target_version)
        else:
            _swap_directory_install(
                launch_root,
                stage_dir,
                from_version=from_version,
                target_version=target_version,
            )
        return "upgraded", "ok", target_version
    except AutoUpgradeError as exc:
        shutil.rmtree(stage_dir, ignore_errors=True)
        return "failed", exc.reason, None
    except UnicodeDecodeError:
        shutil.rmtree(stage_dir, ignore_errors=True)
        return "failed", "sha256sums_invalid_utf8", None
    except Exception:
        shutil.rmtree(stage_dir, ignore_errors=True)
        return "failed", "unexpected_error", None


# ---------------------------------------------------------------------------
# Main Orchestrator & State Persistence
# ---------------------------------------------------------------------------


def _compute_next_retry(status: str, consecutive_failures: int, *, now: float) -> float:
    if status == "upgraded" or status == "noop":
        return 0.0
    if status == "skipped":
        return round(now + SKIP_COOLDOWN_SEC, 3)
    # Exponential backoff: 1h, 2h, 4h, 8h, capped at 12h
    exp = min(4, max(0, consecutive_failures - 1))
    delay = min(ERROR_MAX_BACKOFF_SEC, ERROR_BASE_BACKOFF_SEC * (2 ** exp))
    return round(now + delay, 3)


def _upgrade_installed_plugins(
    *,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
    refresh_remote: bool = True,
    custom_registries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fail-open auto-upgrade for installed non-dev external plugins (never approves privilege escalations)."""
    empty: dict[str, Any] = {
        "ran": False,
        "upgraded": [],
        "up_to_date": [],
        "skipped": [],
        "breaking_blocked": [],
        "escalations_blocked": [],
        "errors": [],
    }
    try:
        cfg_dir = plugin_registry.default_config_dir(config_dir)
        lock_data = plugin_registry.load_lockfile(cfg_dir)
        installed = lock_data.get("plugins") if isinstance(lock_data, dict) else {}
        if not isinstance(installed, dict) or not installed:
            return empty
        non_dev = [
            pid
            for pid, ent in installed.items()
            if isinstance(ent, dict)
            and not ent.get("dev")
            and not ent.get("pinned")
            and not plugin_registry._is_local_dir_source(ent.get("source"))
        ]
        if not non_dev:
            return empty
        res = plugin_registry.update_plugin(
            None,
            config_dir=cfg_dir,
            state_root=state_root,
            approve_escalation=False,
            allow_breaking=False,
            refresh_remote=refresh_remote,
            skip_dev=True,
            skip_local_dir=True,
            custom_registries=custom_registries,
        )
        return {
            "ran": True,
            "upgraded": list(res.get("upgraded_details") or []),
            "up_to_date": list(res.get("up_to_date") or []),
            "skipped": list(res.get("skipped") or []),
            "breaking_blocked": list(res.get("breaking_blocked") or []),
            "escalations_blocked": list(res.get("escalations_blocked") or []),
            "errors": list(res.get("errors") or []),
        }
    except Exception as exc:
        empty["errors"] = [{"id": "*", "error": type(exc).__name__}]
        return empty


def _persist_attempt_state(
    state_dir: pathlib.Path,
    *,
    prev_state: dict[str, Any] | None,
    status: str,
    reason: str,
    target_version: str | None,
    from_version: str | None,
    to_version: str | None,
    install_mode: str,
    now: float,
    upgraded_plugins: list[dict[str, Any]] | None = None,
    escalations_blocked: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    prev = prev_state if isinstance(prev_state, dict) else {}
    prev_fails = int(prev.get("consecutive_failures") or 0)
    if status == "upgraded":
        fails = 0
    elif status == "failed":
        fails = prev_fails + 1
    else:
        fails = prev_fails

    plugs = list(upgraded_plugins or [])
    esc = list(escalations_blocked or [])
    payload: dict[str, Any] = {
        "schema_version": update_check.UPGRADE_STATE_SCHEMA_VERSION,
        "last_attempt_at": round(now, 3),
        "last_attempt_version": target_version,
        "last_status": status,
        "last_reason": reason,
        "install_mode": install_mode,
        "consecutive_failures": fails,
        "next_retry_after": (
            prev.get("next_retry_after") or 0.0
            if install_mode == "plugins"
            else _compute_next_retry(status, fails, now=now)
        ),
        "plugins_next_retry_after": (
            _compute_next_retry(status, fails, now=now)
            if install_mode == "plugins"
            else (prev.get("plugins_next_retry_after") or 0.0)
        ),
        "pending_notice": prev.get("pending_notice"),
    }

    core_did_upgrade = bool(
        status == "upgraded" and from_version and to_version and update_check.is_newer(to_version, from_version)
    )
    if core_did_upgrade:
        payload["pending_notice"] = {
            "from_version": from_version,
            "to_version": to_version,
            "upgraded_at": round(now, 3),
            "install_mode": install_mode,
            "plugins": plugs,
            "escalations_blocked": esc,
            "notified": False,
            "notified_at": None,
        }
    elif plugs and from_version:
        payload["pending_notice"] = {
            "from_version": from_version,
            "to_version": from_version,
            "upgraded_at": round(now, 3),
            "install_mode": "plugins",
            "plugins": plugs,
            "escalations_blocked": esc,
            "notified": False,
            "notified_at": None,
        }

    try:
        update_check.save_upgrade_state(payload, state_dir=state_dir)
    except Exception:
        pass
    return payload


def run_auto_upgrade(
    *,
    launch_root: str | pathlib.Path | None = None,
    state_dir: str | pathlib.Path | None = None,
    target_version: str | None = None,
    config: dict[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    force: bool = False,
    now: float | None = None,
    download_base_url: str = RELEASE_DOWNLOAD_BASE,
    timeout: float = HTTP_DOWNLOAD_TIMEOUT_SEC,
    allow_insecure_url: bool = False,
    include_plugins: bool | None = None,
    plugins_only: bool = False,
    plugin_config_dir: str | pathlib.Path | None = None,
    plugin_state_root: str | pathlib.Path | None = None,
    refresh_plugin_registry: bool = True,
) -> dict[str, Any]:
    """Safely attempt a lock-serialized core + plugin auto-upgrade (fail-open; never raises)."""
    ts = float(now if now is not None else time.time())
    root = pathlib.Path(launch_root) if launch_root is not None else update_check.DEFAULT_LAUNCH_ROOT
    st_dir = update_check.resolve_state_dir(state_dir)
    cfg = config if config is not None else update_check._load_config_safe(None)
    e = env if env is not None else os.environ

    # Self-heal an interrupted directory swap before reading current version
    _recover_interrupted_backup(root)

    from_ver = update_check.read_disk_plugin_version(root)
    if not from_ver:
        return {"ok": False, "status": "skipped", "reason": "unknown_current_version"}

    if not force:
        if update_check.is_remote_check_disabled(config=cfg, env=e):
            return {"ok": False, "status": "skipped", "reason": "disabled"}
        if update_check.resolve_update_mode(config=cfg, env=e) != "auto":
            return {"ok": False, "status": "skipped", "reason": "mode_not_auto"}

    do_plugins = (
        bool(include_plugins)
        if include_plugins is not None
        else update_check.resolve_plugins_auto_update(config=cfg, env=e)
    )
    custom_regs = cfg.get("plugin_registries") if isinstance(cfg, dict) and isinstance(cfg.get("plugin_registries"), list) else None

    lock_path = st_dir / update_check.UPGRADE_LOCK_FILENAME
    with platform_io.try_file_lock(lock_path) as acquired:
        if not acquired:
            return {"ok": False, "status": "skipped", "reason": "lock_busy"}

        prev_state = update_check.load_upgrade_state(st_dir)
        if not force and isinstance(prev_state, dict):
            retry_key = "plugins_next_retry_after" if plugins_only else "next_retry_after"
            try:
                next_retry = float(prev_state.get(retry_key) or 0.0)
            except (TypeError, ValueError):
                next_retry = 0.0
            if next_retry > ts:
                return {
                    "ok": False,
                    "status": "skipped",
                    "reason": "cooldown_active",
                    "next_retry_after": next_retry,
                }

        if plugins_only:
            plug_res = _upgrade_installed_plugins(
                config_dir=plugin_config_dir,
                state_root=plugin_state_root,
                refresh_remote=refresh_plugin_registry,
                custom_registries=custom_regs,
            )
            upgraded_p = plug_res["upgraded"]
            esc_p = plug_res["escalations_blocked"]
            st_p = "upgraded" if upgraded_p else "noop"
            rsn_p = "plugins_upgraded" if upgraded_p else "plugins_up_to_date"
            if upgraded_p:
                _persist_attempt_state(
                    st_dir,
                    prev_state=prev_state,
                    status=st_p,
                    reason=rsn_p,
                    target_version=from_ver,
                    from_version=from_ver,
                    to_version=from_ver,
                    install_mode="plugins",
                    now=ts,
                    upgraded_plugins=upgraded_p,
                    escalations_blocked=esc_p,
                )
            return {
                "ok": True,
                "status": st_p,
                "reason": rsn_p,
                "install_mode": "plugins",
                "from_version": from_ver,
                "to_version": from_ver,
                "target_version": from_ver,
                "plugins": plug_res,
            }

        # Resolve & strictly validate 3-part SemVer target_version
        norm_target = update_check.normalize_semver(target_version) if target_version else None
        if target_version and not norm_target:
            return {"ok": False, "status": "failed", "reason": "invalid_target_version"}
        if not norm_target:
            cache = update_check.load_cache(st_dir)
            if isinstance(cache, dict):
                norm_target = update_check.normalize_semver(str(cache.get("latest_version") or ""))
            if not norm_target or not update_check.is_newer(norm_target, from_ver):
                fetched, fetch_err = update_check.fetch_latest_release_version()
                if fetch_err and not fetched:
                    _persist_attempt_state(
                        st_dir,
                        prev_state=prev_state,
                        status="failed",
                        reason="network_error",
                        target_version=None,
                        from_version=from_ver,
                        to_version=None,
                        install_mode="unknown",
                        now=ts,
                    )
                    return {
                        "ok": False,
                        "status": "failed",
                        "reason": "network_error",
                        "from_version": from_ver,
                        "to_version": from_ver,
                    }
                norm_target = fetched
        if not norm_target or not update_check.is_newer(norm_target, from_ver):
            plug_res = (
                _upgrade_installed_plugins(
                    config_dir=plugin_config_dir,
                    state_root=plugin_state_root,
                    refresh_remote=refresh_plugin_registry,
                    custom_registries=custom_regs,
                )
                if do_plugins
                else {"ran": False, "upgraded": [], "up_to_date": [], "skipped": [], "escalations_blocked": [], "errors": []}
            )
            if plug_res["upgraded"]:
                _persist_attempt_state(
                    st_dir,
                    prev_state=prev_state,
                    status="upgraded",
                    reason="plugins_upgraded",
                    target_version=from_ver,
                    from_version=from_ver,
                    to_version=from_ver,
                    install_mode="plugins",
                    now=ts,
                    upgraded_plugins=plug_res["upgraded"],
                    escalations_blocked=plug_res["escalations_blocked"],
                )
                return {
                    "ok": True,
                    "status": "upgraded",
                    "reason": "plugins_upgraded",
                    "install_mode": "plugins",
                    "from_version": from_ver,
                    "to_version": from_ver,
                    "target_version": from_ver,
                    "plugins": plug_res,
                }
            return {
                "ok": True,
                "status": "noop",
                "reason": "up_to_date",
                "from_version": from_ver,
                "to_version": from_ver,
                "plugins": plug_res,
            }
        if not force and update_check.is_version_snoozed(norm_target, config=cfg):
            return {
                "ok": False,
                "status": "skipped",
                "reason": "version_snoozed",
                "target_version": norm_target,
            }

        # Determine install mode (git checkout vs symlink vs standalone directory)
        try:
            resolved_root = root.resolve()
            has_git = (resolved_root / ".git").exists()
        except OSError:
            has_git = False

        if has_git:
            install_mode = "git"
            status, reason, new_ver = _upgrade_git_checkout(
                root,
                from_version=from_ver,
                timeout=max(10.0, float(timeout)),
            )
        else:
            install_mode = "symlink" if root.is_symlink() else "tarball"
            status, reason, new_ver = _upgrade_tarball_install(
                root,
                from_version=from_ver,
                target_version=norm_target,
                now=ts,
                download_base_url=download_base_url,
                timeout=timeout,
                allow_insecure_url=allow_insecure_url,
            )

        plug_res = (
            _upgrade_installed_plugins(
                config_dir=plugin_config_dir,
                state_root=plugin_state_root,
                refresh_remote=refresh_plugin_registry,
                custom_registries=custom_regs,
            )
            if do_plugins
            else {"ran": False, "upgraded": [], "up_to_date": [], "skipped": [], "escalations_blocked": [], "errors": []}
        )

        _persist_attempt_state(
            st_dir,
            prev_state=prev_state,
            status=status,
            reason=reason,
            target_version=norm_target,
            from_version=from_ver,
            to_version=new_ver,
            install_mode=install_mode,
            now=ts,
            upgraded_plugins=plug_res["upgraded"],
            escalations_blocked=plug_res["escalations_blocked"],
        )

        # Keep update_check.json cache aligned on successful upgrade
        if status == "upgraded" and new_ver:
            update_check.save_cache(
                {
                    "schema_version": update_check.CACHE_SCHEMA_VERSION,
                    "checked_at": round(ts, 3),
                    "ok": True,
                    "latest_version": new_ver,
                    "error": None,
                },
                state_dir=st_dir,
            )

        return {
            "ok": status in ("upgraded", "noop"),
            "status": status,
            "reason": reason,
            "install_mode": install_mode,
            "from_version": from_ver,
            "to_version": new_ver or from_ver,
            "target_version": norm_target,
            "plugins": plug_res,
        }


def _cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="agent-offload background auto-upgrade helper (#128)")
    parser.add_argument("--apply", action="store_true", help="Attempt safe lock-protected upgrade")
    parser.add_argument("--background", action="store_true", help="Detached fail-open background mode (always exit 0)")
    parser.add_argument("--force", action="store_true", help="Bypass mode/cooldown checks for explicit user --apply")
    parser.add_argument("--plugins-only", action="store_true", help="Upgrade installed non-dev plugins only")
    parser.add_argument("--no-plugins", action="store_true", help="Skip installed plugin upgrades")
    parser.add_argument("--target-version", default=None, help="Target 3-part SemVer (e.g. 2.3.0)")
    parser.add_argument("--launch-root", default=None, help="Unresolved installation root path")
    parser.add_argument("--state-dir", default=None, help="Override state directory")
    parser.add_argument("--timeout", type=float, default=HTTP_DOWNLOAD_TIMEOUT_SEC)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if not args.apply:
        return 0
    try:
        res = run_auto_upgrade(
            launch_root=args.launch_root,
            state_dir=args.state_dir,
            target_version=args.target_version,
            force=bool(args.force),
            timeout=args.timeout,
            include_plugins=False if args.no_plugins else None,
            plugins_only=bool(args.plugins_only),
        )
    except Exception:
        if args.background:
            return 0
        res = {"ok": False, "status": "failed", "reason": "unexpected_error"}

    if args.background:
        return 0
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        st = res.get("status")
        if st == "upgraded":
            print(f"✨ Upgraded v{res.get('from_version')} → v{res.get('to_version')} ({res.get('install_mode')})")
        else:
            print(f"Auto-upgrade {st}: {res.get('reason')} (current v{res.get('from_version')})")
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(_cli_main())
