"""Leaf plugin registry, manifest validator, SHA-256 lockfile & lifecycle manager.

Implements Issue #207 (M1-1) per docs/specs/plugins/01-plugin-protocol-and-isolation.md
and 03-marketplace-governance-and-ratings.md.

Architectural invariants:
- 100% Python 3.10+ stdlib + ``platform_io`` ONLY (strict leaf module).
- NEVER imported by ``pre_tool_guard.py`` (AST-enforced in tests/test_architecture.py).
- Zero network calls during offline validation or verify-on-exec.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import io
import ipaddress
import json
import os
import pathlib
import re
import shutil
import socket
import stat
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import platform_io

CURRENT_SCHEMA_VERSION = 1
CURRENT_API_VERSION = "2.0"
SUPPORTED_API_VERSIONS = frozenset({"2.0", "2.1"})
SUPPORTED_RPC_PROTOCOL_VERSIONS = frozenset({"2.0", "2.1"})
DEFAULT_REGISTRY_URL = "https://agentoffload.dev/registry/index.json"
MAX_REGISTRY_BYTES = 10 * 1024 * 1024  # 10 MiB hard cap against OOM / DoS
MAX_ARCHIVE_BYTES = 8 * 1024 * 1024  # 8 MiB hard cap on plugin release tarballs
MAX_ARCHIVE_FILES = 200
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 16 * 1024 * 1024  # 16 MiB zip-bomb defense

_SEGMENT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_TARGET_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_GITHUB_REF_RE = re.compile(
    r"^github:([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?://([^@\s]+))?(?:@(.*))?$"
)
_SUBDIR_SEG_RE = re.compile(r"^[A-Za-z0-9_.-]+$")

VALID_KINDS = frozenset({"connector", "role", "host", "pack", "diagnostic"})
VALID_SUBTYPES = frozenset({
    "personal-agent",
    "coding-cli",
    "gateway-bridge",
    "worker",
    "reviewer",
    "planner",
    "bundle",
    "fingerprint",
})
VALID_TRUST_TIERS = frozenset({"read", "scoped-write", "external"})
TRUST_TIER_RANK = {"read": 0, "scoped-write": 1, "external": 2}
VALID_BILLING_HINTS = frozenset({"free-quota", "subscription", "api", "local-free"})
VALID_OS = frozenset({"macos", "linux", "windows"})
VALID_STATUSES = frozenset({"stable", "preview", "planned", "deprecated", "yanked_security"})
VALID_TRANSPORT_TYPES = frozenset({
    "declarative-role",
    "declarative-pack",
    "declarative-cli",
    "declarative-acp",
    "declarative-http",
    "declarative-host",
    "stdio-rpc",
})
VALID_INTEGRATION_MODES = frozenset({
    "official-api",
    "official-cli",
    "bot-token",
    "local-authorized-bridge",
    "builtin",
    "local-dev",
})
VALID_QUOTA_ISOLATION = frozenset({"independent_consumer", "shared_gateway", "local"})
KNOWN_PROVIDES = frozenset({
    "connector.cli",
    "connector.acp",
    "connector.http",
    "connector.personal_agent",
    "connector.gateway_bridge",
    "role.declarative",
    "host.declarative",
    "pack.bundle",
    "diagnostic.fingerprint",
})
VALID_PRESETS = frozenset({"essentials", "minimal", "all"})
MINIMAL_PRESET_ROLES = frozenset({
    "builtin/researcher",
    "builtin/builder",
    "builtin/code-reviewer",
})
ESSENTIALS_PRESET_ROLES = frozenset({
    "builtin/researcher",
    "builtin/builder",
    "builtin/fast-worker",
    "builtin/architect",
    "builtin/code-reviewer",
    "builtin/plan-checker",
    "builtin/ux-ui-reviewer",
    "builtin/fact-checker",
})


class PluginError(Exception):
    """Base error for plugin registry operations."""


class PluginValidationError(PluginError):
    """Raised when a manifest, ID, or source ref fails validation."""


class PluginIntegrityError(PluginError):
    """Raised when a plugin directory fails SHA-256 / symlink / hardlink checks."""


class PluginTamperedError(PluginIntegrityError):
    """Raised on verify-on-exec mismatch ([UNTRUSTED_PLUGIN_MODIFIED])."""


class PluginYankedError(PluginError):
    """Raised when a plugin version is revoked ([PLUGIN_YANKED_SECURITY])."""


class PrivilegeEscalationError(PluginError):
    """Raised when an upgrade expands permissions/tier without explicit approval."""

    def __init__(self, message: str, escalations: list[str]) -> None:
        super().__init__(message)
        self.escalations = escalations


class NamespaceHijackError(PluginError):
    """Raised when a non-official registry tries to declare builtin/* or official/*."""


# ---------------------------------------------------------------------------
# Path & ID helpers
# ---------------------------------------------------------------------------


def _repo_root() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parent.parent


def default_config_dir(config_dir: str | pathlib.Path | None = None) -> pathlib.Path:
    if config_dir is not None:
        return pathlib.Path(config_dir).expanduser()
    env_dir = os.environ.get("AGENT_OFFLOAD_CONFIG_DIR", "").strip()
    if env_dir:
        return pathlib.Path(env_dir).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return pathlib.Path(xdg).expanduser() / "agent-offload"
    return pathlib.Path.home() / ".config" / "agent-offload"


def default_state_root(state_root: str | pathlib.Path | None = None) -> pathlib.Path:
    if state_root is not None:
        return pathlib.Path(state_root).expanduser()
    return platform_io.default_state_root()


def plugins_dir(config_dir: str | pathlib.Path | None = None) -> pathlib.Path:
    return default_config_dir(config_dir) / "plugins"


def lockfile_path(config_dir: str | pathlib.Path | None = None) -> pathlib.Path:
    return default_config_dir(config_dir) / "plugins-lock.json"


def state_file_path(config_dir: str | pathlib.Path | None = None) -> pathlib.Path:
    return default_config_dir(config_dir) / "plugins_state.json"


def registry_cache_path(state_root: str | pathlib.Path | None = None) -> pathlib.Path:
    return default_state_root(state_root) / "registry_cache.json"


def plugin_data_dir(
    plugin_id: str,
    state_root: str | pathlib.Path | None = None,
) -> pathlib.Path:
    encoded = encode_plugin_id(plugin_id)
    return default_state_root(state_root) / "plugin-data" / encoded


def validate_plugin_id(plugin_id: str) -> bool:
    if not isinstance(plugin_id, str) or "~" in plugin_id or ".." in plugin_id:
        return False
    parts = plugin_id.split("/")
    if len(parts) == 2 and parts[0] in ("builtin", "official", "local"):
        return bool(_SEGMENT_RE.match(parts[1]))
    if len(parts) == 3 and parts[0] == "community":
        return bool(_SEGMENT_RE.match(parts[1]) and _SEGMENT_RE.match(parts[2]))
    return False


def encode_plugin_id(plugin_id: str) -> str:
    if not validate_plugin_id(plugin_id):
        raise PluginValidationError(f"Invalid plugin ID: {plugin_id!r}")
    return plugin_id.replace("/", "~")


def decode_plugin_id(encoded: str) -> str:
    if not isinstance(encoded, str) or "/" in encoded:
        raise PluginValidationError(f"Invalid encoded plugin ID: {encoded!r}")
    candidate = encoded.replace("~", "/")
    if not validate_plugin_id(candidate):
        raise PluginValidationError(f"Invalid encoded plugin ID: {encoded!r}")
    return candidate


def plugin_url_slug(plugin_id: str) -> str:
    if not validate_plugin_id(plugin_id):
        raise PluginValidationError(f"Invalid plugin ID: {plugin_id!r}")
    return plugin_id.replace("/", "-")


def make_plugin_score_key(plugin_id: str, target: str = "default") -> str:
    encoded = encode_plugin_id(plugin_id)
    if not isinstance(target, str) or not _TARGET_RE.match(target):
        raise PluginValidationError(f"Invalid plugin score target: {target!r}")
    return f"plugin:{encoded}/{target}"


def resolve_localized(obj: Any, lang: str = "en") -> tuple[str, bool]:
    """Resolve localized string with explicit zh -> en fallback indicator."""
    if isinstance(obj, str):
        return obj, False
    if not isinstance(obj, dict):
        return "", False
    norm = "zh" if str(lang or "en").lower().startswith("zh") else "en"
    if norm == "zh":
        zh_val = obj.get("zh")
        if isinstance(zh_val, str) and zh_val.strip():
            return zh_val.strip(), False
        en_val = obj.get("en")
        if isinstance(en_val, str) and en_val.strip():
            return en_val.strip(), True
        return "", True
    en_val = obj.get("en")
    return (en_val.strip() if isinstance(en_val, str) else ""), False


def resolve_precedence_order() -> tuple[str, ...]:
    """Canonical Spec 01 §1.2 precedence from highest to lowest."""
    return (
        "cli_override",
        "config_alias_or_role_binding",
        "trusted_project_scene",
        "user_scene",
        "builtin",
    )


def _utc_now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_json_atomic(path: pathlib.Path, payload: dict[str, Any], *, private: bool = True) -> None:
    platform_io.ensure_private_dir(path.parent)
    raw = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = pathlib.Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(raw)
        if private and not platform_io.is_windows():
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
        platform_io.atomic_replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _read_json_file(path: pathlib.Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return dict(default)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else dict(default)
    except (OSError, json.JSONDecodeError):
        return dict(default)


# ---------------------------------------------------------------------------
# Manifest validation
# ---------------------------------------------------------------------------


def _is_safe_rel_path(rel: str) -> bool:
    if not isinstance(rel, str) or not rel.strip():
        return False
    if rel.startswith(("/", "\\")) or ":" in rel.split("/", 1)[0]:
        return False
    parts = pathlib.PurePosixPath(rel.replace("\\", "/")).parts
    return bool(parts) and ".." not in parts


def validate_manifest(manifest: Any) -> dict[str, Any]:
    """Validate an ``ao-plugin.json`` dict against Spec 01 §1-2.

    Returns ``{"ok": bool, "errors": list[str], "warnings": list[str], "forward_compat_skip": bool}``.
    """
    errors: list[str] = []
    warnings: list[str] = []
    forward_compat_skip = False

    if not isinstance(manifest, dict):
        return {
            "ok": False,
            "errors": ["manifest must be a JSON object"],
            "warnings": [],
            "forward_compat_skip": False,
        }

    sv = manifest.get("schema_version")
    if not isinstance(sv, int) or isinstance(sv, bool) or sv < 1:
        errors.append("schema_version must be a positive integer")
    elif sv > CURRENT_SCHEMA_VERSION:
        forward_compat_skip = True
        warnings.append(
            f"schema_version {sv} exceeds supported {CURRENT_SCHEMA_VERSION}; skipping gracefully"
        )

    api_ver = manifest.get("api_version")
    if api_ver not in SUPPORTED_API_VERSIONS:
        errors.append(f"api_version must be one of {sorted(SUPPORTED_API_VERSIONS)}")

    pid = manifest.get("id")
    if not validate_plugin_id(pid):
        errors.append(f"invalid id: {pid!r}")

    ver = manifest.get("version")
    if not isinstance(ver, str) or not _SEMVER_RE.match(ver):
        errors.append(f"version must be SemVer: {ver!r}")

    lic = manifest.get("license")
    if not isinstance(lic, str) or not lic.strip():
        errors.append("license (SPDX identifier) is required")

    kind = manifest.get("kind")
    if kind not in VALID_KINDS:
        errors.append(f"kind must be one of {sorted(VALID_KINDS)}")

    subtype = manifest.get("subtype")
    if subtype not in VALID_SUBTYPES:
        errors.append(f"subtype must be one of {sorted(VALID_SUBTYPES)}")

    for field in ("name", "summary"):
        val = manifest.get(field)
        if not isinstance(val, dict) or not isinstance(val.get("en"), str) or not val["en"].strip():
            errors.append(f"{field}.en must be a non-empty string")
        elif "zh" in val and val["zh"] is not None and not isinstance(val["zh"], str):
            errors.append(f"{field}.zh must be a string when present")

    provides = manifest.get("provides")
    if not isinstance(provides, list) or not provides or not all(isinstance(p, str) and p.strip() for p in provides):
        errors.append("provides must be a non-empty list of strings")
    else:
        unknown = [p for p in provides if p not in KNOWN_PROVIDES]
        if unknown:
            forward_compat_skip = True
            warnings.append(f"unsupported provides extension point(s): {', '.join(unknown)}; skipping gracefully")

    trust_tier = manifest.get("trust_tier")
    if trust_tier not in VALID_TRUST_TIERS:
        errors.append(f"trust_tier must be one of {sorted(VALID_TRUST_TIERS)}")

    billing_hint = manifest.get("billing_hint")
    if billing_hint not in VALID_BILLING_HINTS:
        errors.append(f"billing_hint must be one of {sorted(VALID_BILLING_HINTS)}")

    compat = manifest.get("compatibility")
    if not isinstance(compat, dict):
        errors.append("compatibility must be an object")
    else:
        min_ao = compat.get("min_ao_version")
        if not isinstance(min_ao, str) or not _SEMVER_RE.match(min_ao):
            errors.append(f"compatibility.min_ao_version must be SemVer: {min_ao!r}")
        os_list = compat.get("os")
        if not isinstance(os_list, list) or not os_list or not all(o in VALID_OS for o in os_list):
            errors.append(f"compatibility.os must be a non-empty subset of {sorted(VALID_OS)}")

    transport = manifest.get("transport")
    if not isinstance(transport, dict):
        errors.append("transport must be an object")
    else:
        ttype = transport.get("type")
        if ttype not in VALID_TRANSPORT_TYPES:
            errors.append(f"transport.type must be one of {sorted(VALID_TRANSPORT_TYPES)}")
        elif ttype == "stdio-rpc":
            if kind not in ("connector", "diagnostic"):
                errors.append("transport.type 'stdio-rpc' is restricted strictly to kind='connector' or kind='diagnostic'")
            if transport.get("protocol_version") not in SUPPORTED_RPC_PROTOCOL_VERSIONS:
                errors.append(
                    f"stdio-rpc requires transport.protocol_version in {sorted(SUPPORTED_RPC_PROTOCOL_VERSIONS)}"
                )
            cmd = transport.get("command")
            if not isinstance(cmd, list) or not cmd or not all(isinstance(x, str) and x.strip() for x in cmd):
                errors.append("stdio-rpc requires non-empty string list transport.command")
        elif ttype == "declarative-role":
            if not _is_safe_rel_path(transport.get("entry", "")):
                errors.append("declarative-role requires safe relative transport.entry")
        elif ttype == "declarative-pack":
            members = transport.get("members")
            if not isinstance(members, list) or not members or not all(validate_plugin_id(m) for m in members):
                errors.append("declarative-pack requires non-empty list of valid plugin IDs in transport.members")
        elif ttype == "declarative-cli":
            if not isinstance(transport.get("adapter"), str) or not transport["adapter"].strip():
                errors.append("declarative-cli requires non-empty transport.adapter")
        elif ttype == "declarative-acp":
            cmd = transport.get("command")
            if not isinstance(cmd, list) or not cmd or not all(isinstance(x, str) and x.strip() for x in cmd):
                errors.append("declarative-acp requires non-empty string list transport.command")
            if transport.get("model_control") not in ("acp_set_model", "cli_flag", "none"):
                errors.append("declarative-acp requires model_control in {acp_set_model, cli_flag, none}")
        elif ttype == "declarative-http":
            if transport.get("provider") not in ("openai", "anthropic", "gemini", "ollama"):
                errors.append("declarative-http requires provider in {openai, anthropic, gemini, ollama}")
        elif ttype == "declarative-host":
            if not isinstance(transport.get("host_id"), str) or not transport["host_id"].strip():
                errors.append("declarative-host requires non-empty transport.host_id")

    trust = manifest.get("trust")
    if trust is not None:
        if not isinstance(trust, dict):
            errors.append("trust must be an object when provided")
        else:
            im = trust.get("integration_mode")
            if im is not None and im not in VALID_INTEGRATION_MODES:
                errors.append(f"trust.integration_mode invalid: {im!r}")
            qi = trust.get("quota_isolation")
            if qi is not None and qi not in VALID_QUOTA_ISOLATION:
                errors.append(f"trust.quota_isolation invalid: {qi!r}")
            ww = trust.get("writes_workspace")
            if ww is not None and not isinstance(ww, bool):
                errors.append("trust.writes_workspace must be a boolean")
            perms = trust.get("permissions")
            if perms is not None:
                if not isinstance(perms, dict):
                    errors.append("trust.permissions must be an object")
                else:
                    for key in ("network", "env", "filesystem"):
                        val = perms.get(key)
                        if val is not None and (
                            not isinstance(val, list) or not all(isinstance(x, str) for x in val)
                        ):
                            errors.append(f"trust.permissions.{key} must be a list of strings")

    if kind == "diagnostic":
        if trust_tier != "read":
            errors.append("diagnostic plugins must declare trust_tier='read'")
        if isinstance(trust, dict) and trust.get("writes_workspace") is True:
            errors.append("diagnostic plugins must set trust.writes_workspace=false")

    for opt_bool in ("default_install", "removable"):
        bval = manifest.get(opt_bool)
        if bval is not None and not isinstance(bval, bool):
            errors.append(f"{opt_bool} must be a boolean when provided")

    for ref_list in ("recommends", "conflicts"):
        val = manifest.get(ref_list)
        if val is not None and (not isinstance(val, list) or not all(validate_plugin_id(x) for x in val)):
            errors.append(f"{ref_list} must be a list of valid plugin IDs")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "forward_compat_skip": forward_compat_skip,
    }


# ---------------------------------------------------------------------------
# Full-tree SHA-256 with symlink & POSIX hardlink rejection
# ---------------------------------------------------------------------------


def compute_tree_sha256(root_dir: str | pathlib.Path) -> str:
    """Deterministically hash all files under ``root_dir``.

    Security invariants (Spec 01 §5.1):
    - Rejects ANY symlink inside ``root_dir`` (and symlinked root).
    - Rejects non-regular/non-dir entries (FIFOs, sockets, device nodes).
    - Rejects POSIX hardlinks (``st_nlink > 1``) on regular files.
    - Verifies strict containment inside resolved ``root_dir``.
    """
    root = pathlib.Path(root_dir)
    try:
        root_lstat = os.lstat(root)
    except OSError as exc:
        raise PluginIntegrityError(f"Cannot inspect plugin directory {root}: {exc}") from exc
    if stat.S_ISLNK(root_lstat.st_mode) or not stat.S_ISDIR(root_lstat.st_mode):
        raise PluginIntegrityError(f"Plugin root must be a real directory (not symlink): {root}")

    resolved_root = root.resolve()
    files: list[tuple[str, pathlib.Path, int]] = []
    check_hardlinks = not platform_io.is_windows()

    def _walk(cur_dir: pathlib.Path, rel_prefix: str) -> None:
        with os.scandir(cur_dir) as it:
            entries = sorted(it, key=lambda e: e.name)
        for entry in entries:
            if entry.name in (".git", "__pycache__", ".DS_Store"):
                continue
            full_path = cur_dir / entry.name
            try:
                st = os.lstat(full_path)
            except OSError as exc:
                raise PluginIntegrityError(f"Failed lstat on {full_path}: {exc}") from exc
            if stat.S_ISLNK(st.st_mode):
                raise PluginIntegrityError(
                    f"[UNTRUSTED_PLUGIN_SYMLINK] Symlink forbidden inside plugin tree: {entry.name}"
                )
            rel_posix = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
            if stat.S_ISDIR(st.st_mode):
                _walk(full_path, rel_posix)
            elif stat.S_ISREG(st.st_mode):
                if check_hardlinks and st.st_nlink > 1:
                    raise PluginIntegrityError(
                        f"[UNTRUSTED_PLUGIN_HARDLINK] Hardlinked file forbidden (nlink={st.st_nlink}): {rel_posix}"
                    )
                try:
                    full_path.resolve().relative_to(resolved_root)
                except ValueError as exc:
                    raise PluginIntegrityError(
                        f"[UNTRUSTED_PLUGIN_ESCAPE] Path escapes plugin root: {rel_posix}"
                    ) from exc
                files.append((rel_posix, full_path, st.st_size))
            else:
                raise PluginIntegrityError(f"Unsupported non-regular file in plugin tree: {rel_posix}")

    _walk(root, "")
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


def validate_plugin_dir(plugin_dir: str | pathlib.Path) -> dict[str, Any]:
    """Offline static validation of a plugin directory (manifest + tree integrity)."""
    root = pathlib.Path(plugin_dir)
    manifest_file = root / "ao-plugin.json"
    if not manifest_file.is_file() or manifest_file.is_symlink():
        return {
            "ok": False,
            "errors": [f"Missing or symlinked ao-plugin.json in {root}"],
            "warnings": [],
            "manifest": None,
            "tree_sha256": None,
        }
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "ok": False,
            "errors": [f"Invalid JSON in ao-plugin.json: {exc}"],
            "warnings": [],
            "manifest": None,
            "tree_sha256": None,
        }

    res = validate_manifest(manifest)
    errors = list(res["errors"])
    warnings = list(res["warnings"])

    if res["ok"] and isinstance(manifest.get("transport"), dict):
        ttype = manifest["transport"].get("type")
        if ttype == "declarative-role":
            entry_path = root / manifest["transport"]["entry"]
            if not entry_path.is_file() or entry_path.is_symlink():
                errors.append(f"declarative-role entry file missing or symlinked: {manifest['transport']['entry']}")

    tree_hash: str | None = None
    try:
        tree_hash = compute_tree_sha256(root)
    except PluginIntegrityError as exc:
        errors.append(str(exc))

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "forward_compat_skip": res["forward_compat_skip"],
        "manifest": manifest,
        "tree_sha256": tree_hash,
    }


# ---------------------------------------------------------------------------
# Built-in catalog seed & repo loader
# ---------------------------------------------------------------------------


def _mk_builtin(
    pid: str,
    kind: str,
    subtype: str,
    en_name: str,
    zh_name: str,
    en_summary: str,
    zh_summary: str,
    *,
    provides: list[str],
    trust_tier: str = "read",
    billing_hint: str = "local-free",
    transport: dict[str, Any],
    legacy_alias: str | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "schema_version": 1,
        "api_version": CURRENT_API_VERSION,
        "id": pid,
        "version": "2.0.0",
        "license": "MIT",
        "kind": kind,
        "subtype": subtype,
        "origin": "builtin",
        "verification": "builtin",
        "status": "stable",
        "name": {"en": en_name, "zh": zh_name},
        "summary": {"en": en_summary, "zh": zh_summary},
        "provides": provides,
        "trust_tier": trust_tier,
        "billing_hint": billing_hint,
        "compatibility": {"min_ao_version": "2.0.0", "os": ["macos", "linux", "windows"]},
        "transport": transport,
    }
    if legacy_alias:
        item["legacy_alias"] = legacy_alias
    return item


BUILTIN_PLUGINS_SEED: tuple[dict[str, Any], ...] = (
    # 9 Built-in Agent Connectors
    _mk_builtin("builtin/pi", "connector", "coding-cli", "Pi Coding Agent", "Pi 编码代理",
                "Local Pi CLI with Layer-1 runtime hook guard.", "带运行时护栏的本地 Pi CLI。",
                provides=["connector.cli"], trust_tier="scoped-write", billing_hint="api",
                transport={"type": "declarative-cli", "adapter": "builtin:pi"}, legacy_alias="pi"),
    _mk_builtin("builtin/opencode", "connector", "coding-cli", "OpenCode CLI", "OpenCode CLI",
                "OpenCode local CLI and ACP connector.", "OpenCode 本地 CLI 与 ACP 连接器。",
                provides=["connector.cli", "connector.acp"], trust_tier="scoped-write", billing_hint="api",
                transport={"type": "declarative-cli", "adapter": "builtin:opencode"}, legacy_alias="opencode"),
    _mk_builtin("builtin/kimi", "connector", "coding-cli", "Kimi Code CLI", "Kimi Code CLI",
                "Kimi Code local CLI and ACP connector.", "Kimi Code 本地 CLI 与 ACP 连接器。",
                provides=["connector.cli", "connector.acp"], trust_tier="scoped-write", billing_hint="api",
                transport={"type": "declarative-cli", "adapter": "builtin:kimi"}, legacy_alias="kimi"),
    _mk_builtin("builtin/grok-cli", "connector", "coding-cli", "Grok Build CLI", "Grok Build CLI",
                "Local Grok CLI with plan-mode read guard and sandboxed write.", "支持 plan 只读护栏与沙箱写入的本地 Grok CLI。",
                provides=["connector.cli"], trust_tier="scoped-write", billing_hint="api",
                transport={"type": "declarative-cli", "adapter": "builtin:grok-cli"}, legacy_alias="grok"),
    _mk_builtin("builtin/codex", "connector", "coding-cli", "Codex CLI", "Codex CLI",
                "OpenAI Codex CLI with OS sandbox execution.", "带 OS 沙箱的 Codex CLI 连接器。",
                provides=["connector.cli"], trust_tier="scoped-write", billing_hint="subscription",
                transport={"type": "declarative-cli", "adapter": "builtin:codex"}, legacy_alias="codex"),
    _mk_builtin("builtin/claude-cli", "connector", "coding-cli", "Claude Code CLI", "Claude Code CLI",
                "Claude CLI worker with plan-mode read guard.", "支持 plan 只读模式的 Claude CLI 执行器。",
                provides=["connector.cli"], trust_tier="scoped-write", billing_hint="subscription",
                transport={"type": "declarative-cli", "adapter": "builtin:claude-cli"}, legacy_alias="claude"),
    _mk_builtin("builtin/gemini-cli", "connector", "coding-cli", "Gemini CLI", "Gemini CLI",
                "Google Gemini CLI read-only & ACP worker.", "Google Gemini CLI 只读与 ACP 连接器。",
                provides=["connector.cli", "connector.acp"], trust_tier="read", billing_hint="free-quota",
                transport={"type": "declarative-cli", "adapter": "builtin:gemini-cli"}, legacy_alias="gemini"),
    _mk_builtin("builtin/acp", "connector", "coding-cli", "Generic ACP Runner", "通用 ACP 执行器",
                "Stdlib JSON-RPC ACP adapter configured via agents.json.", "通过 agents.json 驱动的零依赖 ACP 连接器。",
                provides=["connector.acp"], trust_tier="scoped-write", billing_hint="api",
                transport={"type": "declarative-acp", "command": ["acp"], "model_control": "acp_set_model"}, legacy_alias="acp"),
    _mk_builtin("builtin/api", "connector", "coding-cli", "Zero-Cold-Start HTTP API", "零冷启动 HTTP API",
                "Sub-second stdlib HTTP adapter for OpenAI/Anthropic/Gemini/Ollama.", "亚秒级零依赖 HTTP 适配器（支持 OpenAI/Anthropic/Gemini/Ollama）。",
                provides=["connector.http"], trust_tier="read", billing_hint="api",
                transport={"type": "declarative-http", "provider": "openai"}, legacy_alias="api"),
    # 4 Built-in Host Bridges
    _mk_builtin("builtin/host-claude-code", "host", "bundle", "Claude Code Host", "Claude Code 宿主",
                "Hooks, native cheap subagent compiler and skill bridge for Claude Code.", "Claude Code 宿主 Hook 与原生便宜子代理桥接。",
                provides=["host.declarative"], transport={"type": "declarative-host", "host_id": "claude-code"}),
    _mk_builtin("builtin/host-codex", "host", "bundle", "Codex Host", "Codex 宿主",
                "Hooks and multi-agent native subagent bridge for Codex.", "Codex 宿主 Hook 与原生多代理桥接。",
                provides=["host.declarative"], transport={"type": "declarative-host", "host_id": "codex"}),
    _mk_builtin("builtin/host-cursor", "host", "bundle", "Cursor Host", "Cursor 宿主",
                "PreToolUse/SubagentStart hooks and native agents for Cursor.", "Cursor 宿主 Hook 与原生子代理编译。",
                provides=["host.declarative"], transport={"type": "declarative-host", "host_id": "cursor"}),
    _mk_builtin("builtin/host-antigravity", "host", "bundle", "Antigravity Host", "Antigravity 宿主",
                "Native hook, rule, and CLI-first bridge for Antigravity.", "Antigravity 宿主 Hook、规则与 CLI-First 桥接。",
                provides=["host.declarative"], transport={"type": "declarative-host", "host_id": "antigravity"}),
    # 8 Built-in Specialist Roles
    _mk_builtin("builtin/researcher", "role", "worker", "Researcher", "调研人员",
                "Read-only multi-file codebase exploration and external research.", "只读代码库探索与外部深度调研。",
                provides=["role.declarative"], transport={"type": "declarative-role", "entry": "scenes/research.md"}, legacy_alias="research"),
    _mk_builtin("builtin/builder", "role", "worker", "Builder", "代码执行工人",
                "Scoped multi-file edits with targeted verification tests.", "严格范围受控的多文件编辑与定向单测。",
                provides=["role.declarative"], trust_tier="scoped-write",
                transport={"type": "declarative-role", "entry": "scenes/exec.md"}, legacy_alias="exec"),
    _mk_builtin("builtin/fast-worker", "role", "worker", "Fast Extractor", "极速提取器",
                "Tool-less sub-second extraction, summaries, and formatting.", "无工具亚秒级文本提取、摘要与格式整理。",
                provides=["role.declarative"], transport={"type": "declarative-role", "entry": "scenes/fast.md"}, legacy_alias="fast"),
    _mk_builtin("builtin/architect", "role", "planner", "Architect", "系统架构师",
                "Independent blind architecture design and systems-level spec review.", "独立盲方案设计与系统级架构评审。",
                provides=["role.declarative"], transport={"type": "declarative-role", "entry": "scenes/independent-plan.md"}, legacy_alias="independent-plan"),
    _mk_builtin("builtin/code-reviewer", "role", "reviewer", "Code Reviewer", "代码审查官",
                "De-empowered adversarial diff review (max 2 rounds, --council).", "去权化对抗式 Diff 审查（最多 2 轮，支持异构评审）。",
                provides=["role.declarative"], transport={"type": "declarative-role", "entry": "scenes/review-diff.md"}, legacy_alias="review-diff"),
    _mk_builtin("builtin/plan-checker", "role", "reviewer", "Plan Checker", "方案核查官",
                "Fact-check Brain's finished plan against real repo files before coding.", "编码前对照仓库源码核验方案真伪。",
                provides=["role.declarative"], transport={"type": "declarative-role", "entry": "scenes/check-plan.md"}, legacy_alias="check-plan"),
    _mk_builtin("builtin/ux-ui-reviewer", "role", "reviewer", "UX/UI Reviewer", "UX/UI 体验审查官",
                "Audits user journeys, visual hierarchy, density, EN/ZH parity, and error states.", "审查用户旅程、视觉层级、信息密度、双语一致性与空/错态。",
                provides=["role.declarative"], transport={"type": "declarative-role", "entry": "scenes/ux-ui-review.md"}, legacy_alias="ux-ui-review"),
    _mk_builtin("builtin/fact-checker", "role", "worker", "Fact Checker", "事实核查官",
                "External web source verification table (requires --allow-external).", "外部网络来源事实核查表（需显式外部授权）。",
                provides=["role.declarative"], trust_tier="external",
                transport={"type": "declarative-role", "entry": "scenes/fact-check.md"}, legacy_alias="fact-check"),
    # 2 Built-in Featured Packs
    _mk_builtin("builtin/pack-spec-review", "pack", "bundle", "Spec Review Committee", "Spec 多视角评审委员会",
                "Curated 4-angle built-in review committee (Architect, Plan Checker, Code & UX/UI Reviewer).",
                "内置 4 视角评审委员会组合包（架构师、方案核查、代码与 UX/UI 审查官）。",
                provides=["pack.bundle"],
                transport={"type": "declarative-pack", "members": ["builtin/architect", "builtin/plan-checker", "builtin/code-reviewer", "builtin/ux-ui-reviewer"], "featured_series": True}),
    _mk_builtin("builtin/pack-research-writing", "pack", "bundle", "Research -> Writing Pack", "深度调研到写作套装",
                "Curated research and fact-checking workflow ready for Personal Agent connectors.",
                "面向 Personal Agent 的调研与事实核查组合包。",
                provides=["pack.bundle"],
                transport={"type": "declarative-pack", "members": ["builtin/researcher", "builtin/fact-checker"], "featured_series": True}),
)


def load_builtin_plugins(repo_root: str | pathlib.Path | None = None) -> dict[str, dict[str, Any]]:
    """Load built-in plugin manifests from repo ``registry/plugins/builtin/`` or seed fallback."""
    root = pathlib.Path(repo_root) if repo_root is not None else _repo_root()
    builtin_dir = root / "registry" / "plugins" / "builtin"
    result: dict[str, dict[str, Any]] = {item["id"]: dict(item) for item in BUILTIN_PLUGINS_SEED}
    if builtin_dir.is_dir():
        for jf in sorted(builtin_dir.glob("*.json")):
            try:
                data = json.loads(jf.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            v = validate_manifest(data)
            if v["ok"] and isinstance(data.get("id"), str) and data["id"].startswith("builtin/"):
                entry = dict(data)
                entry.setdefault("origin", "builtin")
                entry.setdefault("verification", "builtin")
                entry.setdefault("status", "stable")
                result[entry["id"]] = entry
    return result


# Canonical legacy connector aliases (Spec / Issue #211). Unknown aliases sort by id.
_CONNECTOR_ALIAS_ORDER: tuple[str, ...] = (
    "pi", "opencode", "kimi", "claude", "grok", "codex", "gemini", "api", "acp",
)
_CONNECTOR_ALIAS_INDEX: dict[str, int] = {alias: i for i, alias in enumerate(_CONNECTOR_ALIAS_ORDER)}

# Canonical host_id order. Unknown hosts sort by plugin id.
_HOST_ID_ORDER: tuple[str, ...] = ("cursor", "claude-code", "codex", "antigravity")
_HOST_ID_INDEX: dict[str, int] = {host_id: i for i, host_id in enumerate(_HOST_ID_ORDER)}

# Canonical built-in role order (Spec 02 §3). Unknown roles sort by plugin id.
_CANONICAL_ROLE_ORDER: tuple[str, ...] = (
    "researcher",
    "builder",
    "fast-worker",
    "architect",
    "code-reviewer",
    "plan-checker",
    "ux-ui-reviewer",
    "fact-checker",
)
_ROLE_ORDER_INDEX: dict[str, int] = {slug: i for i, slug in enumerate(_CANONICAL_ROLE_ORDER)}


def _transport_dict(manifest: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(manifest, dict):
        return {}
    transport = manifest.get("transport")
    return transport if isinstance(transport, dict) else {}


def _transport_type_of(manifest: dict[str, Any] | None, fallback: Any = None) -> str | None:
    ttype = _transport_dict(manifest).get("type")
    if isinstance(ttype, str) and ttype.strip():
        return ttype.strip()
    if isinstance(fallback, str) and fallback.strip():
        return fallback.strip()
    return None


def list_builtin_connectors(repo_root: str | pathlib.Path | None = None) -> list[dict[str, Any]]:
    """Built-in ``kind=connector`` manifests in canonical legacy-alias order.

    Order is ``pi, opencode, kimi, claude, grok, codex, gemini, api, acp``,
    then any remaining connectors sorted by plugin id.
    """
    plugins = load_builtin_plugins(repo_root)
    connectors = [item for item in plugins.values() if item.get("kind") == "connector"]

    def _sort_key(manifest: dict[str, Any]) -> tuple[Any, ...]:
        alias = manifest.get("legacy_alias")
        pid = str(manifest.get("id") or "")
        if isinstance(alias, str) and alias in _CONNECTOR_ALIAS_INDEX:
            return (0, _CONNECTOR_ALIAS_INDEX[alias], pid)
        return (1, pid, "")

    connectors.sort(key=_sort_key)
    return connectors


def list_builtin_hosts(repo_root: str | pathlib.Path | None = None) -> list[dict[str, Any]]:
    """Built-in ``kind=host`` manifests in canonical ``host_id`` order.

    Order is ``cursor, claude-code, codex, antigravity``, then any remaining
    hosts sorted by plugin id.
    """
    plugins = load_builtin_plugins(repo_root)
    hosts = [item for item in plugins.values() if item.get("kind") == "host"]

    def _sort_key(manifest: dict[str, Any]) -> tuple[Any, ...]:
        host_id = _transport_dict(manifest).get("host_id")
        pid = str(manifest.get("id") or "")
        if isinstance(host_id, str) and host_id in _HOST_ID_INDEX:
            return (0, _HOST_ID_INDEX[host_id], pid)
        return (1, pid, "")

    hosts.sort(key=_sort_key)
    return hosts


def connector_alias_map(repo_root: str | pathlib.Path | None = None) -> dict[str, str]:
    """Map legacy connector aliases (``grok``, ``claude``, ``pi``, ...) to plugin ids."""
    mapping: dict[str, str] = {}
    for manifest in list_builtin_connectors(repo_root):
        alias = manifest.get("legacy_alias")
        pid = manifest.get("id")
        if not isinstance(alias, str) or not isinstance(pid, str):
            continue
        key = alias.strip().lower()
        if key and key not in mapping:
            mapping[key] = pid
    return mapping


def _role_scene_slug(manifest: dict[str, Any]) -> str:
    alias = manifest.get("legacy_alias")
    if isinstance(alias, str) and alias.strip():
        return alias.strip().lower()
    entry = _transport_dict(manifest).get("entry")
    if isinstance(entry, str) and entry.strip():
        return pathlib.Path(entry.strip()).stem.lower()
    pid = str(manifest.get("id") or "")
    return pid.split("/", 1)[1].lower() if "/" in pid else pid.lower()


def list_builtin_roles(repo_root: str | pathlib.Path | None = None) -> list[dict[str, Any]]:
    """Built-in ``kind=role`` manifests in canonical Spec 02 order."""
    plugins = load_builtin_plugins(repo_root)
    roles = [item for item in plugins.values() if item.get("kind") == "role"]

    def _sort_key(manifest: dict[str, Any]) -> tuple[Any, ...]:
        pid = str(manifest.get("id") or "")
        short = pid.split("/", 1)[1] if "/" in pid else pid
        if short in _ROLE_ORDER_INDEX:
            return (0, _ROLE_ORDER_INDEX[short], pid)
        return (1, pid, "")

    roles.sort(key=_sort_key)
    return roles


def role_alias_map(repo_root: str | pathlib.Path | None = None) -> dict[str, str]:
    """Map legacy scene slugs, short role names, and full ``builtin/<role>`` IDs to scene slugs."""
    mapping: dict[str, str] = {}
    for manifest in list_builtin_roles(repo_root):
        pid = str(manifest.get("id") or "").strip().lower()
        slug = _role_scene_slug(manifest)
        if not pid or not slug:
            continue
        short = pid.split("/", 1)[1] if "/" in pid else pid
        for key in (slug, short, pid):
            if key and key not in mapping:
                mapping[key] = slug
    return mapping


def role_id_for_slug(raw: str, repo_root: str | pathlib.Path | None = None) -> str | None:
    """Resolve a legacy scene slug, short role name, or ``builtin/<role>`` ID to its plugin ID."""
    key = (raw or "").strip().lower()
    if not key:
        return None
    for manifest in list_builtin_roles(repo_root):
        pid = str(manifest.get("id") or "").strip().lower()
        slug = _role_scene_slug(manifest)
        short = pid.split("/", 1)[1] if "/" in pid else pid
        if key in (slug, short, pid):
            return str(manifest.get("id"))
    return None


def resolve_role_slug(
    raw: str,
    *,
    config_dir: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Resolve a role/scene identifier to canonical scene slug, plugin ID, and toggle state."""
    key = (raw or "").strip().lower()
    if key.startswith("plugin:"):
        key = key[len("plugin:"):].strip()
    aliases = role_alias_map(repo_root)
    slug = aliases.get(key, key)
    pid = role_id_for_slug(key, repo_root) or role_id_for_slug(slug, repo_root)
    manifest = load_builtin_plugins(repo_root).get(pid) if pid else None
    enabled = True
    if pid:
        state = load_plugins_state(config_dir)
        disabled = set(state.get("disabled") or [])
        enabled = pid not in disabled
    return {
        "slug": slug,
        "plugin_id": pid,
        "enabled": enabled,
        "manifest": manifest,
    }


def resolve_pack_roles(
    pack_id: str,
    *,
    config_dir: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Resolve a committee pack (e.g. ``builtin/pack-spec-review``) to its member role IDs & slugs."""
    raw = (pack_id or "").strip().lower()
    if raw.startswith("plugin:"):
        raw = raw[len("plugin:"):].strip()
    if not raw:
        raise ValueError("[CONFIG_ERROR] Empty pack id.")

    builtins = load_builtin_plugins(repo_root)
    candidate_ids = [raw]
    if "/" not in raw:
        candidate_ids.append(f"builtin/{raw}")

    resolved_pid: str | None = None
    manifest: dict[str, Any] | None = None
    for cand in candidate_ids:
        if cand in builtins:
            resolved_pid = cand
            manifest = builtins[cand]
            break

    cfg_dir = default_config_dir(config_dir)
    if manifest is None:
        if not validate_plugin_id(raw):
            raise ValueError(f"[CONFIG_ERROR] Invalid pack id {pack_id!r}.")
        lock = load_lockfile(cfg_dir)
        plugins = lock.get("plugins") if isinstance(lock.get("plugins"), dict) else {}
        entry = plugins.get(raw) if isinstance(plugins, dict) else None
        if isinstance(entry, dict):
            loaded, integrity_err = _verified_manifest_from_lock_entry(cfg_dir, raw, entry)
            if integrity_err is not None or loaded is None:
                raise ValueError(integrity_err or f"[UNTRUSTED_PLUGIN_MODIFIED] Pack {raw!r} failed verification.")
            resolved_pid = raw
            manifest = loaded

    if manifest is None or not resolved_pid:
        raise ValueError(f"[CONFIG_ERROR] Unknown pack {pack_id!r}.")
    if manifest.get("kind") != "pack":
        raise ValueError(
            f"[CONFIG_ERROR] Plugin {resolved_pid!r} is kind={manifest.get('kind')!r}, expected 'pack'."
        )
    state = load_plugins_state(cfg_dir)
    if resolved_pid in set(state.get("disabled") or []):
        raise ValueError(
            f"[CONFIG_ERROR] Pack '{resolved_pid}' is disabled. Re-enable with `offload.py plugin on {resolved_pid}`."
        )

    raw_members = _transport_dict(manifest).get("members")
    if not isinstance(raw_members, list) or not raw_members:
        raise ValueError(f"[CONFIG_ERROR] Pack '{resolved_pid}' declares no member roles.")

    member_ids: list[str] = []
    member_slugs: list[str] = []
    seen_slugs: set[str] = set()
    for item in raw_members:
        if not isinstance(item, str) or not item.strip():
            continue
        info = resolve_role_slug(item, config_dir=cfg_dir, repo_root=repo_root)
        slug = str(info.get("slug") or "").strip()
        if not slug or slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        member_ids.append(str(info.get("plugin_id") or item.strip()))
        member_slugs.append(slug)

    if not member_slugs:
        raise ValueError(f"[CONFIG_ERROR] Pack '{resolved_pid}' resolved zero valid role members.")

    return {
        "pack_id": resolved_pid,
        "members": member_ids,
        "slugs": member_slugs,
        "manifest": manifest,
    }


def _verified_manifest_from_lock_entry(
    cfg_dir: pathlib.Path,
    plugin_id: str,
    entry: dict[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """Load an installed plugin manifest with strict path containment and tree SHA-256 check."""
    recorded_path = entry.get("install_path")
    expected_sha = str(entry.get("tree_sha256") or "").strip()
    if recorded_path or expected_sha:
        try:
            inst_dir = _resolve_contained_install_path(cfg_dir, plugin_id, recorded_path)
        except PluginIntegrityError as exc:
            return None, str(exc)
        if inst_dir.is_symlink():
            return None, f"[UNTRUSTED_PLUGIN_SYMLINK] Install path is a symlink: {inst_dir}"
        if inst_dir.is_dir():
            if expected_sha:
                try:
                    actual_sha = compute_tree_sha256(inst_dir)
                except PluginIntegrityError as exc:
                    return None, str(exc)
                if actual_sha != expected_sha:
                    return None, (
                        f"[UNTRUSTED_PLUGIN_MODIFIED] Plugin {plugin_id!r} tree_sha256 mismatch "
                        f"(expected {expected_sha[:12]}, got {actual_sha[:12]})"
                    )
            manifest_file = inst_dir / "ao-plugin.json"
            if manifest_file.is_symlink():
                return None, f"[UNTRUSTED_PLUGIN_SYMLINK] Manifest is a symlink: {manifest_file}"
            if manifest_file.is_file():
                loaded = _read_json_file(manifest_file, {})
                if loaded:
                    return loaded, None
        elif expected_sha:
            return None, f"[UNTRUSTED_PLUGIN_MODIFIED] Plugin {plugin_id!r} install directory missing"
    nested = entry.get("manifest")
    if isinstance(nested, dict) and nested:
        return dict(nested), None
    return dict(entry), None


def _connector_resolution(
    *,
    kind: str,
    backend: Any,
    plugin_id: str | None,
    transport_type: str | None,
    manifest: dict[str, Any] | None,
    error: str | None = None,
) -> dict[str, Any]:
    resolved: dict[str, Any] = {
        "kind": kind,
        "backend": backend,
        "plugin_id": plugin_id,
        "transport_type": transport_type,
        "manifest": manifest,
    }
    if error is not None:
        resolved["error"] = error
    return resolved


def resolve_connector_target(
    raw: str,
    *,
    config_dir: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Resolve a legacy alias, ``builtin/<slug>``, ``plugin:<id>``, ``auto``, or ``custom``.

    Ids are matched lowercase. ``auto`` / ``custom`` are sentinels (no plugin).
    Built-ins win over the installed lockfile. Non-connectors, missing installs,
    and malformed ids return a structured result instead of raising.
    """
    original = raw if isinstance(raw, str) else ""
    key = original.strip().lower()

    if key == "auto":
        return _connector_resolution(
            kind="auto", backend="auto", plugin_id=None, transport_type=None, manifest=None,
        )
    if key == "custom":
        return _connector_resolution(
            kind="custom",
            backend="custom",
            plugin_id=None,
            transport_type="declarative-cli",
            manifest=None,
        )

    pid: str | None = None
    if key.startswith("plugin:"):
        pid = key[len("plugin:"):].strip()
        if not validate_plugin_id(pid):
            return _connector_resolution(
                kind="invalid",
                backend=original,
                plugin_id=pid,
                transport_type=None,
                manifest=None,
                error="Invalid plugin id",
            )
    elif key.startswith("builtin/"):
        if not validate_plugin_id(key):
            return _connector_resolution(
                kind="unknown", backend=original, plugin_id=None, transport_type=None, manifest=None,
            )
        pid = key
    else:
        pid = connector_alias_map(repo_root).get(key)
        if not pid:
            return _connector_resolution(
                kind="unknown", backend=original, plugin_id=None, transport_type=None, manifest=None,
            )

    builtins = load_builtin_plugins(repo_root)
    manifest = builtins.get(pid)
    if isinstance(manifest, dict):
        transport_type = _transport_type_of(manifest)
        if manifest.get("kind") != "connector":
            return _connector_resolution(
                kind="not_connector",
                backend=original,
                plugin_id=pid,
                transport_type=transport_type,
                manifest=manifest,
            )
        alias = manifest.get("legacy_alias")
        backend_name = alias.strip() if isinstance(alias, str) and alias.strip() else pid.split("/", 1)[1]
        return _connector_resolution(
            kind="builtin",
            backend=backend_name,
            plugin_id=pid,
            transport_type=transport_type,
            manifest=manifest,
        )

    cfg_dir = default_config_dir(config_dir)
    lock = load_lockfile(cfg_dir)
    plugins = lock.get("plugins") if isinstance(lock.get("plugins"), dict) else {}
    entry = plugins.get(pid) if isinstance(plugins, dict) else None
    if isinstance(entry, dict):
        lock_transport = entry.get("transport_type")
        lock_t = lock_transport.strip() if isinstance(lock_transport, str) and lock_transport.strip() else None
        manifest, integrity_err = _verified_manifest_from_lock_entry(cfg_dir, pid, entry)
        if integrity_err is not None or manifest is None:
            return _connector_resolution(
                kind="untrusted",
                backend=f"plugin:{pid}",
                plugin_id=pid,
                transport_type=lock_t,
                manifest=None,
                error=integrity_err or f"[UNTRUSTED_PLUGIN_MODIFIED] Failed to verify plugin {pid!r}",
            )
        kind_name = manifest.get("kind") or entry.get("kind")
        manifest_t = _transport_type_of(manifest, lock_t)
        # Dual-check: if EITHER the pinned lock entry OR manifest says stdio-rpc, enforce stdio-rpc.
        transport_type = "stdio-rpc" if (lock_t == "stdio-rpc" or manifest_t == "stdio-rpc") else manifest_t
        if kind_name != "connector":
            return _connector_resolution(
                kind="not_connector",
                backend=f"plugin:{pid}",
                plugin_id=pid,
                transport_type=transport_type,
                manifest=manifest,
            )
        return _connector_resolution(
            kind="external",
            backend=f"plugin:{pid}",
            plugin_id=pid,
            transport_type=transport_type,
            manifest=manifest,
        )

    return _connector_resolution(
        kind="missing",
        backend=f"plugin:{pid}",
        plugin_id=pid,
        transport_type=None,
        manifest=None,
    )


# ---------------------------------------------------------------------------
# Registry cache & namespace hijack prevention
# ---------------------------------------------------------------------------


def parse_registry_payload(
    payload: Any,
    *,
    source_tier: str = "official",
) -> dict[str, dict[str, Any]]:
    """Parse and validate a registry index payload.

    Security invariant (Spec 03 §1.3):
    Any non-official / custom registry (``source_tier != 'official'``) attempting
    to declare or override ``builtin/*`` or ``official/*`` fails closed with
    ``NamespaceHijackError``.
    """
    if not isinstance(payload, dict):
        raise PluginValidationError("Registry index must be a JSON object")
    raw_plugins = payload.get("plugins")
    if not isinstance(raw_plugins, list):
        raise PluginValidationError("Registry index missing 'plugins' list")

    entries: dict[str, dict[str, Any]] = {}
    for item in raw_plugins:
        if not isinstance(item, dict):
            raise PluginValidationError("Registry entry must be an object")
        pid = item.get("id")
        if not validate_plugin_id(pid):
            raise PluginValidationError(f"Registry contains invalid plugin ID: {pid!r}")
        if source_tier != "official" and (pid.startswith("builtin/") or pid.startswith("official/")):
            raise NamespaceHijackError(
                f"[NAMESPACE_HIJACK_BLOCKED] Custom registry cannot declare protected namespace: {pid}"
            )
        if pid in entries:
            raise PluginValidationError(f"Duplicate plugin ID in registry: {pid}")
        status = item.get("status", "stable")
        if status not in VALID_STATUSES:
            raise PluginValidationError(f"Invalid status {status!r} for {pid}")
        entries[pid] = dict(item)
    return entries


def load_registry_cache(state_root: str | pathlib.Path | None = None) -> dict[str, Any]:
    path = registry_cache_path(state_root)
    data = _read_json_file(path, {"schema_version": 1, "fetched_at": None, "plugins": []})
    entries: dict[str, dict[str, Any]] = {}
    for item in data.get("plugins", []) if isinstance(data.get("plugins"), list) else []:
        if isinstance(item, dict) and validate_plugin_id(item.get("id", "")):
            entries[item["id"]] = item
    return {
        "path": str(path),
        "exists": path.exists(),
        "fetched_at": data.get("fetched_at"),
        "source_url": data.get("source_url"),
        "entries": entries,
    }


def _cache_age_seconds(fetched_at: str | None) -> float | None:
    if not fetched_at:
        return None
    try:
        dt = _dt.datetime.fromisoformat(fetched_at.replace("Z", "+00:00"))
        return max(0.0, (_dt.datetime.now(_dt.timezone.utc) - dt).total_seconds())
    except ValueError:
        return None


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject redirects downgrading from https or targeting loopback/non-https schemes."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_registry_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_FAKE_IP_TUN_NET = ipaddress.ip_network("198.18.0.0/15")  # RFC 2544 TUN fake-IP pool (Clash/Surge/Mihomo)
_DNS_REFLECTION_SUFFIXES = (".local", ".internal", ".nip.io", ".sslip.io", ".xip.io", ".localtest.me")


def _assert_public_ip_literal(raw_ip: str, target_url: str, *, allow_fake_ip_tun: bool = False) -> None:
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
        raise PluginValidationError(
            f"Registry URL cannot target non-public IP address: {target_url!r}"
        )


def _validate_registry_url(target_url: str) -> None:
    parsed = urllib.parse.urlparse(target_url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or not host:
        raise PluginValidationError(
            f"Registry URL must use https:// scheme with valid host: {target_url!r}"
        )
    if parsed.username or parsed.password:
        raise PluginValidationError(
            f"Registry URL cannot include embedded credentials: {target_url!r}"
        )
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host.endswith(_DNS_REFLECTION_SUFFIXES):
        raise PluginValidationError(
            f"Registry URL cannot target loopback/local host: {target_url!r}"
        )
    if host.isdigit() or (host.startswith("0x") and all(c in "0123456789abcdef" for c in host[2:])):
        raise PluginValidationError(
            f"Registry URL cannot use numeric IP literal host: {target_url!r}"
        )
    try:
        _assert_public_ip_literal(host, target_url, allow_fake_ip_tun=False)
        return
    except ValueError:
        pass
    # Defense-in-depth against DNS rebinding to loopback/private/metadata IPs
    # while allowing local Clash/Surge/Mihomo RFC 2544 fake-IP TUN resolvers (198.18.0.0/15).
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
    except OSError:
        return
    for info in infos:
        sockaddr = info[4]
        if sockaddr and isinstance(sockaddr[0], str):
            try:
                _assert_public_ip_literal(sockaddr[0], target_url, allow_fake_ip_tun=True)
            except ValueError:
                continue


def refresh_registry_cache(
    url: str | None = None,
    *,
    state_root: str | pathlib.Path | None = None,
    timeout: float = 15.0,
    custom_registries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fetch official + optional custom registries and write ``registry_cache.json`` atomically."""
    primary_url = url or DEFAULT_REGISTRY_URL
    merged: dict[str, dict[str, Any]] = {}
    opener = urllib.request.build_opener(_HttpsOnlyRedirectHandler())

    def _fetch_json(target_url: str) -> Any:
        _validate_registry_url(target_url)
        req = urllib.request.Request(
            target_url,
            headers={"User-Agent": "agent-offload-plugin-registry/2.0", "Accept": "application/json"},
        )
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_REGISTRY_BYTES + 1)
            if len(raw) > MAX_REGISTRY_BYTES:
                raise PluginValidationError(
                    f"Registry response exceeds {MAX_REGISTRY_BYTES} byte limit: {target_url}"
                )
            return json.loads(raw.decode("utf-8"))

    primary_tier = "official" if primary_url == DEFAULT_REGISTRY_URL else "custom"
    primary_payload = _fetch_json(primary_url)
    merged.update(parse_registry_payload(primary_payload, source_tier=primary_tier))

    for reg in custom_registries or []:
        if not isinstance(reg, dict) or not reg.get("url"):
            continue
        custom_payload = _fetch_json(str(reg["url"]))
        custom_entries = parse_registry_payload(custom_payload, source_tier="custom")
        for pid, entry in custom_entries.items():
            if pid not in merged:
                merged[pid] = entry

    fetched_at = _utc_now_iso()
    cache_payload = {
        "schema_version": 1,
        "fetched_at": fetched_at,
        "source_url": primary_url,
        "plugins": [merged[k] for k in sorted(merged)],
    }
    cache_file = registry_cache_path(state_root)
    with platform_io.file_lock(cache_file.parent / ".registry_cache.lock"):
        _write_json_atomic(cache_file, cache_payload, private=True)
    return {
        "ok": True,
        "path": str(cache_file),
        "fetched_at": fetched_at,
        "count": len(merged),
    }


def _check_yanked_in_cache(
    plugin_id: str,
    version: str | None,
    state_root: str | pathlib.Path | None = None,
) -> str | None:
    cache = load_registry_cache(state_root)
    entry = cache["entries"].get(plugin_id)
    if not entry:
        return None
    yanked_versions = entry.get("yanked_versions")
    if entry.get("status") == "yanked_security":
        # Fail-closed: missing, empty, or non-list yanked_versions revokes ALL versions
        if not isinstance(yanked_versions, list) or not yanked_versions or version is None or version in yanked_versions:
            return str(entry.get("yank_reason") or "revoked for security reasons")
    # Unconditional version-level revocation even after newer versions become stable/preview
    if isinstance(yanked_versions, list) and version is not None and version in yanked_versions:
        return str(entry.get("yank_reason") or f"version {version} revoked for security reasons")
    return None


_STRICT_STABLE_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def _parse_stable_semver(raw: str | None) -> tuple[int, int, int] | None:
    """Parse strict 3-part SemVer (excluding prereleases like 0.2.0-beta.1)."""
    m = _STRICT_STABLE_SEMVER_RE.match(str(raw or "").strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _is_major_semver_jump(cur_ver: str | None, new_ver: str | None) -> bool:
    cur_sv = _parse_stable_semver(cur_ver)
    new_sv = _parse_stable_semver(new_ver)
    if cur_sv is None or new_sv is None:
        return False
    return new_sv[0] > cur_sv[0]


def _is_local_dir_source(src: str | None) -> bool:
    raw = str(src or "").strip()
    if not raw or raw.startswith(("http://", "https://")):
        return False
    try:
        return pathlib.Path(raw).is_dir()
    except OSError:
        return False


def _extract_breaking_meta(entry: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(entry, dict):
        return {"breaking": False, "breaking_notes": None, "auth_migration": None, "release_notes_url": None}
    breaking = bool(entry.get("breaking", False))
    notes = entry.get("breaking_notes")
    if not isinstance(notes, (dict, str)):
        notes = None
    auth_mig = entry.get("auth_migration")
    if not isinstance(auth_mig, dict):
        auth_mig = None
    rel_url = entry.get("release_notes_url")
    if not isinstance(rel_url, str) or not rel_url.strip():
        rel_url = None
    return {
        "breaking": breaking,
        "breaking_notes": notes,
        "auth_migration": auth_mig,
        "release_notes_url": rel_url,
    }


def plugin_backups_dir(state_root: str | pathlib.Path | None = None) -> pathlib.Path:
    return default_state_root(state_root) / "plugin-backups"


def _snapshot_plugin_backup(
    plugin_id: str,
    version: str,
    installed_dir: pathlib.Path,
    state_root: str | pathlib.Path | None = None,
    *,
    expected_tree_sha256: str | None = None,
) -> dict[str, Any] | None:
    """Copy a verified installed plugin tree into a rollback backup directory.

    Does NOT delete prior backup generations until the caller commits the new
    lockfile pointer via ``_prune_old_plugin_backups``.
    """
    if not installed_dir.is_dir() or installed_dir.is_symlink():
        return None
    encoded = encode_plugin_id(plugin_id)
    safe_ver = re.sub(r"[^A-Za-z0-9._-]+", "_", str(version or "unknown")).strip("._") or "unknown"
    backups_root = plugin_backups_dir(state_root)
    plugin_bak_root = backups_root / encoded
    plugin_bak_root.mkdir(parents=True, exist_ok=True)
    tmp_dir = pathlib.Path(tempfile.mkdtemp(prefix=f".bak-{encoded}-", dir=str(plugin_bak_root)))
    try:
        stage_dir = tmp_dir / safe_ver
        _copy_verified_tree(installed_dir, stage_dir)
        tree_sha = compute_tree_sha256(stage_dir)
        if expected_tree_sha256 and tree_sha.lower() != expected_tree_sha256.strip().lower():
            return None
        dir_name = f"{safe_ver}-{tree_sha[:12]}"
        final_dir = plugin_bak_root / dir_name
        if final_dir.exists():
            # Already snapshotted identically (e.g. retry of same version/hash)
            if final_dir.is_dir() and not final_dir.is_symlink() and compute_tree_sha256(final_dir) == tree_sha:
                return {
                    "backup_version": str(version),
                    "backup_tree_sha256": tree_sha,
                    "backup_rel_path": f"{encoded}/{dir_name}",
                }
            shutil.rmtree(final_dir, ignore_errors=True)
        os.replace(stage_dir, final_dir)
        return {
            "backup_version": str(version),
            "backup_tree_sha256": tree_sha,
            "backup_rel_path": f"{encoded}/{dir_name}",
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _prune_old_plugin_backups(
    plugin_id: str,
    keep_rel_path: str | None,
    state_root: str | pathlib.Path | None = None,
) -> None:
    """Keep only the committed backup generation after a successful upgrade."""
    encoded = encode_plugin_id(plugin_id)
    plugin_bak_root = plugin_backups_dir(state_root) / encoded
    if not plugin_bak_root.is_dir():
        return
    keep_name = pathlib.PurePosixPath(keep_rel_path).name if keep_rel_path else None
    for existing in list(plugin_bak_root.iterdir()):
        if existing.name.startswith(".bak-") or (keep_name and existing.name == keep_name):
            continue
        if existing.is_dir() and not existing.is_symlink():
            shutil.rmtree(existing, ignore_errors=True)
        else:
            existing.unlink(missing_ok=True)


def _is_breaking_update(
    old_lock_entry: dict[str, Any],
    candidate_manifest: dict[str, Any] | None,
) -> tuple[bool, bool, dict[str, Any]]:
    """Return ``(is_breaking, major_jump, bmeta)`` consistently across check & update."""
    bmeta = _extract_breaking_meta(candidate_manifest)
    if not isinstance(candidate_manifest, dict):
        return False, False, bmeta
    old_ver = str(old_lock_entry.get("version") or "")
    new_ver = str(candidate_manifest.get("version") or "")
    major_jump = _is_major_semver_jump(old_ver, new_ver)
    old_mode = str(old_lock_entry.get("integration_mode") or "").strip()
    new_trust = candidate_manifest.get("trust") if isinstance(candidate_manifest.get("trust"), dict) else {}
    new_mode = str(new_trust.get("integration_mode") or "").strip()
    mode_changed = bool(old_mode and new_mode and old_mode != new_mode)
    is_breaking = bool(bmeta["breaking"] or major_jump or bmeta["auth_migration"] is not None or mode_changed)
    return is_breaking, major_jump, bmeta


# ---------------------------------------------------------------------------
# Lockfile & state management
# ---------------------------------------------------------------------------


def load_lockfile(config_dir: str | pathlib.Path | None = None) -> dict[str, Any]:
    path = lockfile_path(config_dir)
    data = _read_json_file(path, {"schema_version": 1, "plugins": {}})
    if not isinstance(data.get("plugins"), dict):
        data["plugins"] = {}
    return data


def load_plugins_state(config_dir: str | pathlib.Path | None = None) -> dict[str, Any]:
    path = state_file_path(config_dir)
    data = _read_json_file(
        path,
        {"schema_version": 1, "preset": "essentials", "disabled": [], "enabled": [], "user_removed": []},
    )
    if not isinstance(data.get("disabled"), list):
        data["disabled"] = []
    if not isinstance(data.get("enabled"), list):
        data["enabled"] = []
    if not isinstance(data.get("user_removed"), list):
        data["user_removed"] = []
    return data


def _extract_permissions(manifest: dict[str, Any]) -> dict[str, list[str]]:
    trust = manifest.get("trust") if isinstance(manifest.get("trust"), dict) else {}
    perms = trust.get("permissions") if isinstance(trust.get("permissions"), dict) else {}
    return {
        "network": sorted(set(perms.get("network") or [])),
        "env": sorted(set(perms.get("env") or [])),
        "filesystem": sorted(set(perms.get("filesystem") or [])),
    }


def detect_privilege_escalation(
    old_lock_entry: dict[str, Any],
    new_manifest: dict[str, Any],
) -> list[str]:
    """Compare previous approved lock entry against a candidate update manifest."""
    escalations: list[str] = []

    old_tier = str(old_lock_entry.get("trust_tier", "read"))
    new_tier = str(new_manifest.get("trust_tier", "read"))
    if TRUST_TIER_RANK.get(new_tier, 0) > TRUST_TIER_RANK.get(old_tier, 0):
        escalations.append(f"trust_tier escalated: {old_tier} -> {new_tier}")

    old_transport = str(old_lock_entry.get("transport_type", ""))
    new_transport = str((new_manifest.get("transport") or {}).get("type", ""))
    if old_transport != "stdio-rpc" and new_transport == "stdio-rpc":
        escalations.append(f"transport escalated from Tier-1 ({old_transport}) to Tier-2 (stdio-rpc)")

    old_writes = bool(old_lock_entry.get("writes_workspace", False))
    new_trust = new_manifest.get("trust") if isinstance(new_manifest.get("trust"), dict) else {}
    new_writes = bool(new_trust.get("writes_workspace", False))
    if not old_writes and new_writes:
        escalations.append("writes_workspace escalated: false -> true")

    old_perms = old_lock_entry.get("permissions") if isinstance(old_lock_entry.get("permissions"), dict) else {}
    new_perms = _extract_permissions(new_manifest)
    for bucket in ("network", "env", "filesystem"):
        added = sorted(set(new_perms[bucket]) - set(old_perms.get(bucket) or []))
        if added:
            escalations.append(f"added permissions.{bucket}: {', '.join(added)}")

    return escalations


# ---------------------------------------------------------------------------
# Transactional install / update / verify-on-exec / remove
# ---------------------------------------------------------------------------


def _copy_verified_tree(src: pathlib.Path, dst: pathlib.Path) -> None:
    """Copy a pre-verified directory tree without following symlinks."""
    dst.mkdir(parents=True, exist_ok=False)
    for entry in sorted(src.iterdir(), key=lambda p: p.name):
        if entry.name in (".git", "__pycache__", ".DS_Store"):
            continue
        target = dst / entry.name
        if entry.is_symlink():
            raise PluginIntegrityError(f"[UNTRUSTED_PLUGIN_SYMLINK] Symlink forbidden: {entry.name}")
        if entry.is_dir():
            _copy_verified_tree(entry, target)
        elif entry.is_file():
            shutil.copy2(entry, target, follow_symlinks=False)


def _parse_github_source_ref(source: str) -> tuple[str, str, str | None, str]:
    """Parse ``github:owner/repo[//subdir]@<40-hex-sha>`` with strict monorepo subdir checks."""
    m = _GITHUB_REF_RE.match(source.strip())
    if not m:
        raise PluginValidationError(f"Invalid GitHub plugin ref: {source!r}")
    owner, repo, subdir_raw, ref = m.group(1), m.group(2), m.group(3), (m.group(4) or "").strip()
    if not ref or not _SHA40_RE.match(ref):
        raise PluginValidationError(
            f"Floating Git refs are forbidden; pin a 40-char commit SHA: github:{owner}/{repo}@<40-hex-sha>"
        )
    subdir: str | None = None
    if subdir_raw is not None:
        if "\\" in subdir_raw or subdir_raw.startswith("/") or subdir_raw.endswith("/"):
            raise PluginValidationError(f"Invalid monorepo subdirectory in GitHub ref: {subdir_raw!r}")
        segs = subdir_raw.split("/")
        if not segs or any(seg in ("", ".", "..") or not _SUBDIR_SEG_RE.match(seg) for seg in segs):
            raise PluginValidationError(f"Unsafe monorepo subdirectory in GitHub ref: {subdir_raw!r}")
        subdir = "/".join(segs)
    return owner, repo, subdir, ref


def _validate_github_source_ref(source: str) -> tuple[str, str, str]:
    owner, repo, _subdir, ref = _parse_github_source_ref(source)
    return owner, repo, ref


def _extract_verified_tarball_bytes(
    raw_bytes: bytes,
    dest_dir: pathlib.Path,
    *,
    expected_archive_sha256: str | None = None,
) -> pathlib.Path:
    """Verify optional archive SHA-256 and safely extract a plugin .tar.gz into ``dest_dir``.

    Security invariants:
    - Enforces compressed size, file count, and total uncompressed size caps.
    - Rejects symlinks, hardlinks, device nodes, absolute paths, and ``..`` traversal.
    - Flattens a single common top-level directory (e.g. ``magpie-bridge/ao-plugin.json``).
    """
    if len(raw_bytes) > MAX_ARCHIVE_BYTES:
        raise PluginIntegrityError(
            f"Plugin archive exceeds {MAX_ARCHIVE_BYTES} byte safety cap ({len(raw_bytes)} bytes)."
        )
    if expected_archive_sha256:
        if not _SHA256_RE.match(expected_archive_sha256):
            raise PluginValidationError(f"Invalid expected archive_sha256: {expected_archive_sha256!r}")
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if not hmac.compare_digest(actual_sha, expected_archive_sha256):
            raise PluginIntegrityError(
                f"[UNTRUSTED_PLUGIN_MODIFIED] Archive SHA-256 mismatch: expected {expected_archive_sha256}, got {actual_sha}"
            )

    dest = dest_dir.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    file_count = 0
    total_bytes = 0
    extracted_paths: list[tuple[list[str], bytes]] = []

    try:
        with tarfile.open(fileobj=io.BytesIO(raw_bytes), mode="r:gz") as tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk():
                    raise PluginIntegrityError(
                        f"[UNTRUSTED_PLUGIN_SYMLINK] Link entry forbidden in plugin archive: {member.name!r}"
                    )
                if member.isdir():
                    continue
                if not member.isfile():
                    raise PluginIntegrityError(
                        f"Unsupported non-regular tar entry in plugin archive: {member.name!r}"
                    )
                norm_name = member.name.replace("\\", "/")
                if norm_name.startswith("/") or "\x00" in norm_name:
                    raise PluginIntegrityError(
                        f"[UNTRUSTED_PLUGIN_ESCAPE] Absolute/unsafe path in plugin archive: {member.name!r}"
                    )
                parts = [p for p in norm_name.split("/") if p not in ("", ".")]
                if not parts or any(p == ".." or ":" in p for p in parts):
                    raise PluginIntegrityError(
                        f"[UNTRUSTED_PLUGIN_ESCAPE] Path traversal or unsafe segment forbidden in plugin archive: {member.name!r}"
                    )
                file_count += 1
                if file_count > MAX_ARCHIVE_FILES:
                    raise PluginIntegrityError(f"Plugin archive exceeds {MAX_ARCHIVE_FILES} file limit.")
                if member.size < 0 or total_bytes + member.size > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                    raise PluginIntegrityError(
                        f"Plugin archive exceeds {MAX_ARCHIVE_UNCOMPRESSED_BYTES} byte uncompressed limit."
                    )
                fh = tf.extractfile(member)
                if fh is None:
                    raise PluginIntegrityError(f"Could not read archive entry: {member.name!r}")
                data = fh.read(MAX_ARCHIVE_UNCOMPRESSED_BYTES - total_bytes + 1)
                total_bytes += len(data)
                if total_bytes > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                    raise PluginIntegrityError(
                        f"Plugin archive exceeds {MAX_ARCHIVE_UNCOMPRESSED_BYTES} byte uncompressed limit."
                    )
                extracted_paths.append((parts, data))
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise PluginIntegrityError(f"Failed to unpack plugin archive: {exc}") from exc

    if not extracted_paths:
        raise PluginValidationError("Plugin archive is empty.")

    # Flatten a single top-level directory if every file shares the same prefix segment
    top_segments = {parts[0] for parts, _ in extracted_paths}
    strip_prefix = len(top_segments) == 1 and all(len(parts) >= 2 for parts, _ in extracted_paths)
    rel_entries: list[tuple[list[str], str, bytes]] = []
    seen_rel_lower: set[str] = set()
    dir_prefixes_lower: set[str] = set()
    for parts, data in extracted_paths:
        rel_parts = parts[1:] if strip_prefix else parts
        rel_key = "/".join(rel_parts).lower()
        if rel_key in seen_rel_lower:
            raise PluginIntegrityError(
                f"[UNTRUSTED_PLUGIN_MODIFIED] Duplicate or case-colliding path in plugin archive: {'/'.join(rel_parts)}"
            )
        seen_rel_lower.add(rel_key)
        for i in range(1, len(rel_parts)):
            dir_prefixes_lower.add("/".join(rel_parts[:i]).lower())
        rel_entries.append((rel_parts, rel_key, data))

    for rel_parts, rel_key, _ in rel_entries:
        if rel_key in dir_prefixes_lower:
            raise PluginIntegrityError(
                f"[UNTRUSTED_PLUGIN_MODIFIED] File/directory path collision in plugin archive: {'/'.join(rel_parts)}"
            )

    for rel_parts, _, data in rel_entries:
        out_path = (dest / pathlib.Path(*rel_parts)).resolve()
        try:
            out_path.relative_to(dest)
        except ValueError as exc:
            raise PluginIntegrityError(
                f"[UNTRUSTED_PLUGIN_ESCAPE] Extracted file escapes destination: {'/'.join(rel_parts)}"
            ) from exc
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(data)
        except OSError as exc:
            raise PluginIntegrityError(
                f"Failed writing extracted plugin file {'/'.join(rel_parts)}: {exc}"
            ) from exc
    return dest


def _fetch_verified_plugin_tarball(
    download_url: str,
    dest_dir: pathlib.Path,
    *,
    expected_archive_sha256: str | None = None,
    timeout: float = 15.0,
) -> pathlib.Path:
    """Download a pinned HTTPS plugin release tarball and safely extract it."""
    _validate_registry_url(download_url)
    opener = urllib.request.build_opener(_HttpsOnlyRedirectHandler())
    req = urllib.request.Request(
        download_url,
        headers={"User-Agent": "agent-offload-plugin-registry/2.0", "Accept": "application/octet-stream"},
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_ARCHIVE_BYTES + 1)
    except urllib.error.URLError as exc:
        raise PluginValidationError(f"Failed downloading plugin archive {download_url}: {exc}") from exc
    return _extract_verified_tarball_bytes(raw, dest_dir, expected_archive_sha256=expected_archive_sha256)


def install_plugin(
    source: str,
    *,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
    dev: bool = False,
    approve_escalation: bool = False,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Transactionally install or upgrade a plugin with SHA-256 pinning and rollback."""
    cfg_dir = default_config_dir(config_dir)
    platform_io.ensure_private_dir(cfg_dir)
    p_dir = plugins_dir(cfg_dir)
    platform_io.ensure_private_dir(p_dir)
    staging_root = cfg_dir / ".staging"
    platform_io.ensure_private_dir(staging_root)

    commit_sha: str | None = None
    src_path: pathlib.Path | None = None
    source_display: str | None = None
    expected_plugin_id: str | None = None
    temp_fetch_dir: pathlib.Path | None = None

    if source.startswith("github:"):
        _owner, _repo, _subdir, commit_sha = _parse_github_source_ref(source)
        raise PluginValidationError(
            f"Remote GitHub fetch for {source} is not yet enabled offline; clone locally and install from directory."
        )

    candidate = pathlib.Path(source).expanduser()
    try:
        if candidate.exists():
            src_path = candidate
        elif validate_plugin_id(source):
            expected_plugin_id = source
            cache = load_registry_cache(state_root)
            reg_entry = cache["entries"].get(source)
            if not reg_entry:
                raise PluginValidationError(
                    f"Plugin {source!r} not found in local registry cache. Run `offload.py plugin refresh` or pass a local directory."
                )
            if reg_entry.get("status") == "planned":
                raise PluginValidationError(f"Plugin {source!r} is currently planned and not yet available to install.")
            if reg_entry.get("status") == "yanked_security":
                reason = reg_entry.get("yank_reason") or "security revocation"
                raise PluginYankedError(f"[PLUGIN_YANKED_SECURITY] Refusing to install yanked plugin {source}: {reason}")
            local_src = reg_entry.get("local_source")
            dl_url = str(reg_entry.get("download_url") or "").strip()
            if local_src and pathlib.Path(local_src).expanduser().is_dir():
                src_path = pathlib.Path(local_src).expanduser()
                source_display = f"registry:{source}"
                commit_sha = reg_entry.get("commit_sha")
                expected_sha256 = expected_sha256 or reg_entry.get("tree_sha256")
            elif dl_url:
                pinned_tree = expected_sha256 or reg_entry.get("tree_sha256")
                if not pinned_tree or not _SHA256_RE.match(str(pinned_tree)):
                    raise PluginIntegrityError(
                        f"[UNTRUSTED_PLUGIN_MODIFIED] Refusing remote tarball install for {source} without a 64-char pinned tree_sha256."
                    )
                temp_fetch_dir = pathlib.Path(tempfile.mkdtemp(prefix="fetch-", dir=str(staging_root)))
                src_path = _fetch_verified_plugin_tarball(
                    dl_url,
                    temp_fetch_dir / "unpacked",
                    expected_archive_sha256=reg_entry.get("archive_sha256"),
                )
                source_display = dl_url
                commit_sha = reg_entry.get("commit_sha")
                expected_sha256 = str(pinned_tree)
            else:
                raise PluginValidationError(
                    f"Registry entry {source!r} requires remote download; clone pinned source and pass local directory."
                )
        else:
            raise PluginValidationError(f"Plugin source not found or invalid: {source!r}")

        # Step 1: Validate source before staging (catches symlinks/hardlinks/manifest errors early)
        validation = validate_plugin_dir(src_path)
        if not validation["ok"]:
            raise PluginValidationError(
                "Plugin validation failed: " + "; ".join(validation["errors"])
            )

        manifest = validation["manifest"]
        pid = manifest["id"]
        if expected_plugin_id and pid != expected_plugin_id:
            raise PluginIntegrityError(
                f"[UNTRUSTED_PLUGIN_MODIFIED] Manifest ID mismatch: requested {expected_plugin_id!r}, archive declared {pid!r}"
            )
        if pid.startswith("builtin/"):
            raise PluginValidationError(f"Cannot overwrite built-in plugin via add: {pid}")
        version = manifest["version"]
        src_sha = validation["tree_sha256"]

        if expected_sha256:
            if not _SHA256_RE.match(expected_sha256):
                raise PluginValidationError(f"Invalid expected_sha256: {expected_sha256!r}")
            if not hmac.compare_digest(src_sha, expected_sha256):
                raise PluginIntegrityError(
                    f"[UNTRUSTED_PLUGIN_MODIFIED] SHA-256 mismatch for {pid}: expected {expected_sha256}, got {src_sha}"
                )

        yank_reason = _check_yanked_in_cache(pid, version, state_root)
        if yank_reason is not None:
            raise PluginYankedError(f"[PLUGIN_YANKED_SECURITY] {pid}@{version}: {yank_reason}")

        encoded = encode_plugin_id(pid)
        target_dir = p_dir / encoded

        lock_guard = cfg_dir / ".plugins-lock.lock"
        with platform_io.file_lock(lock_guard):
            lock_data = load_lockfile(cfg_dir)
            old_entry = lock_data["plugins"].get(pid)
            if isinstance(old_entry, dict):
                escalations = detect_privilege_escalation(old_entry, manifest)
                if escalations and not approve_escalation:
                    raise PrivilegeEscalationError(
                        f"[PRIVILEGE_ESCALATION_BLOCKED] Upgrade of {pid} requires explicit approval: "
                        + "; ".join(escalations),
                        escalations,
                    )

            stage_dir = pathlib.Path(tempfile.mkdtemp(prefix=f"stage-{encoded}-", dir=str(staging_root)))
            stage_payload = stage_dir / "payload"
            backup_dir: pathlib.Path | None = None
            moved_aside = False
            promoted = False
            try:
                _copy_verified_tree(src_path, stage_payload)
                staged_sha = compute_tree_sha256(stage_payload)
                if not hmac.compare_digest(staged_sha, src_sha):
                    raise PluginIntegrityError(
                        f"[UNTRUSTED_PLUGIN_MODIFIED] Staged tree hash drifted for {pid}"
                    )

                if target_dir.exists():
                    backup_dir = pathlib.Path(tempfile.mkdtemp(prefix=f"bak-{encoded}-", dir=str(staging_root))) / "old"
                    shutil.move(str(target_dir), str(backup_dir))
                    moved_aside = True

                shutil.move(str(stage_payload), str(target_dir))
                promoted = True

                trust_obj = manifest.get("trust") if isinstance(manifest.get("trust"), dict) else {}
                new_entry = {
                    "id": pid,
                    "version": version,
                    "kind": manifest["kind"],
                    "subtype": manifest["subtype"],
                    "origin": "local" if dev or pid.startswith("local/") else pid.split("/", 1)[0],
                    "source": source_display or str(src_path.resolve()),
                    "commit_sha": commit_sha,
                    "install_path": str(target_dir),
                    "tree_sha256": staged_sha,
                    "transport_type": manifest["transport"]["type"],
                    "trust_tier": manifest["trust_tier"],
                    "writes_workspace": bool(trust_obj.get("writes_workspace", False)),
                    "permissions": _extract_permissions(manifest),
                    "dev": bool(dev),
                    "installed_at": _utc_now_iso(),
                }
                lock_data["plugins"][pid] = new_entry
                _write_json_atomic(lockfile_path(cfg_dir), lock_data, private=True)

                # Ensure plugin is enabled in state (remove from disabled and user_removed tombstones)
                st = load_plugins_state(cfg_dir)
                state_changed = False
                if pid in st["disabled"]:
                    st["disabled"] = [x for x in st["disabled"] if x != pid]
                    state_changed = True
                if pid in st["user_removed"]:
                    st["user_removed"] = [x for x in st["user_removed"] if x != pid]
                    state_changed = True
                if state_changed:
                    _write_json_atomic(state_file_path(cfg_dir), st, private=True)

                return {
                    "ok": True,
                    "action": "updated" if old_entry else "installed",
                    "plugin": new_entry,
                    "warnings": validation["warnings"],
                }
            except Exception:
                if promoted and target_dir.exists():
                    shutil.rmtree(target_dir, ignore_errors=True)
                if moved_aside and backup_dir and backup_dir.exists() and not target_dir.exists():
                    shutil.move(str(backup_dir), str(target_dir))
                raise
            finally:
                shutil.rmtree(stage_dir, ignore_errors=True)
                if backup_dir and backup_dir.parent.exists():
                    shutil.rmtree(backup_dir.parent, ignore_errors=True)
    finally:
        if temp_fetch_dir is not None:
            shutil.rmtree(temp_fetch_dir, ignore_errors=True)


def _resolve_contained_install_path(
    cfg_dir: pathlib.Path,
    plugin_id: str,
    recorded_path: Any,
) -> pathlib.Path:
    """Resolve and strictly contain an installed plugin path under ``plugins_dir(cfg_dir)``."""
    base_dir = plugins_dir(cfg_dir).resolve()
    expected = base_dir / encode_plugin_id(plugin_id)
    if not recorded_path:
        return expected
    cand = pathlib.Path(str(recorded_path))
    if cand.is_symlink():
        raise PluginIntegrityError(f"[UNTRUSTED_PLUGIN_SYMLINK] Install path is a symlink: {cand}")
    resolved = cand.resolve()
    if resolved != expected:
        raise PluginIntegrityError(
            f"[UNTRUSTED_PLUGIN_ESCAPE] Recorded install_path escapes expected plugin root for {plugin_id}"
        )
    return expected


def verify_plugin_on_exec(
    plugin_id: str,
    *,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Verify integrity and security yank status right before launching an installed plugin."""
    if not validate_plugin_id(plugin_id):
        raise PluginValidationError(f"Invalid plugin ID: {plugin_id!r}")

    cfg_dir = default_config_dir(config_dir)
    lock_data = load_lockfile(cfg_dir)
    entry = lock_data["plugins"].get(plugin_id)
    if not isinstance(entry, dict):
        raise PluginValidationError(f"Plugin is not installed in lockfile: {plugin_id}")

    yank_reason = _check_yanked_in_cache(plugin_id, entry.get("version"), state_root)
    if yank_reason is not None:
        raise PluginYankedError(
            f"[PLUGIN_YANKED_SECURITY] Refusing to run yanked plugin {plugin_id}@{entry.get('version')}: {yank_reason}"
        )

    install_path = _resolve_contained_install_path(cfg_dir, plugin_id, entry.get("install_path"))
    if not install_path.is_dir():
        raise PluginTamperedError(
            f"[UNTRUSTED_PLUGIN_MODIFIED] Installed plugin directory missing for {plugin_id}: {install_path}"
        )

    actual_sha = compute_tree_sha256(install_path)
    pinned_sha = str(entry.get("tree_sha256", ""))
    if not pinned_sha or not hmac.compare_digest(actual_sha, pinned_sha):
        raise PluginTamperedError(
            f"[UNTRUSTED_PLUGIN_MODIFIED] Tree SHA-256 mismatch for {plugin_id}: "
            f"pinned={pinned_sha[:12]}... actual={actual_sha[:12]}..."
        )

    val = validate_plugin_dir(install_path)
    if not val["ok"]:
        raise PluginValidationError(
            f"Installed plugin manifest invalid for {plugin_id}: " + "; ".join(val["errors"])
        )
    return {
        "ok": True,
        "id": plugin_id,
        "version": entry.get("version"),
        "tree_sha256": actual_sha,
        "forward_compat_skip": val["forward_compat_skip"],
        "warnings": val["warnings"],
        "manifest": val["manifest"],
        "lock_entry": entry,
    }


def pin_plugin(
    plugin_id: str,
    *,
    pinned: bool = True,
    config_dir: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Pin or unpin an installed plugin so auto-update / Update All respects user freeze."""
    validate_plugin_id(plugin_id)
    cfg_dir = default_config_dir(config_dir)
    guard = lockfile_path(cfg_dir).with_suffix(".lock")
    with platform_io.file_lock(guard):
        lock_data = load_lockfile(cfg_dir)
        entry = lock_data["plugins"].get(plugin_id)
        if not isinstance(entry, dict):
            raise PluginValidationError(f"Plugin not installed: {plugin_id}")
        entry["pinned"] = bool(pinned)
        entry["pinned_version"] = str(entry.get("version") or "") if pinned else None
        _write_json_atomic(lockfile_path(cfg_dir), lock_data)
        return {
            "id": plugin_id,
            "pinned": bool(pinned),
            "pinned_version": entry["pinned_version"],
            "version": str(entry.get("version") or ""),
        }


def rollback_plugin(
    plugin_id: str,
    *,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Atomically roll back an installed plugin to its single verified prior backup and auto-pin."""
    validate_plugin_id(plugin_id)
    cfg_dir = default_config_dir(config_dir)
    backups_root = plugin_backups_dir(state_root).resolve()
    guard = lockfile_path(cfg_dir).with_suffix(".lock")

    with platform_io.file_lock(guard):
        lock_data = load_lockfile(cfg_dir)
        entry = lock_data["plugins"].get(plugin_id)
        if not isinstance(entry, dict):
            raise PluginValidationError(f"Plugin not installed: {plugin_id}")

        bak_ver = str(entry.get("backup_version") or "").strip()
        bak_sha = str(entry.get("backup_tree_sha256") or "").strip().lower()
        bak_rel = str(entry.get("backup_rel_path") or "").strip()
        if not bak_ver or not bak_sha or not _SHA256_RE.match(bak_sha) or not bak_rel:
            raise PluginIntegrityError(
                f"[ROLLBACK_UNAVAILABLE] Plugin '{plugin_id}' has no verified backup_tree_sha256 in lockfile."
            )

        yank_reason = _check_yanked_in_cache(plugin_id, bak_ver, state_root)
        if yank_reason:
            raise PluginYankedError(
                f"[PLUGIN_YANKED_SECURITY] Refusing rollback of '{plugin_id}' to yanked version {bak_ver}: {yank_reason}"
            )

        bak_dir = (backups_root / bak_rel)
        if bak_dir.is_symlink() or not bak_dir.is_dir():
            raise PluginIntegrityError(f"[ROLLBACK_MISSING] Backup directory missing or symlink for '{plugin_id}'.")
        try:
            bak_dir.resolve().relative_to(backups_root)
        except ValueError as exc:
            raise PluginIntegrityError(f"[ROLLBACK_PATH_ESCAPE] Backup path escapes backups dir for '{plugin_id}'.") from exc

        val = validate_plugin_dir(bak_dir)
        if not val["ok"]:
            raise PluginIntegrityError(f"[ROLLBACK_INVALID] Backup manifest invalid: {'; '.join(val['errors'])}")
        actual_sha = str(val["tree_sha256"] or "").lower()
        if actual_sha != bak_sha:
            raise PluginIntegrityError(
                f"[UNTRUSTED_PLUGIN_MODIFIED] Backup tree SHA-256 mismatch for '{plugin_id}' "
                f"(expected {bak_sha[:12]}, got {actual_sha[:12]})."
            )

        p_root = plugins_dir(cfg_dir)
        p_root.mkdir(parents=True, exist_ok=True)
        encoded = encode_plugin_id(plugin_id)
        final_dir = p_root / encoded
        tmp_stage_root = pathlib.Path(tempfile.mkdtemp(prefix=f".rollback-{encoded}-", dir=str(p_root)))
        stage_dir = tmp_stage_root / "tree"
        prev_live_dir = tmp_stage_root / "prev_live"
        moved_live = False
        promoted = False
        preserve_tmp = False
        try:
            _copy_verified_tree(bak_dir, stage_dir)
            if final_dir.exists():
                os.replace(final_dir, prev_live_dir)
                moved_live = True
            os.replace(stage_dir, final_dir)
            promoted = True

            restored_manifest = val["manifest"]
            restored_trust = restored_manifest.get("trust") if isinstance(restored_manifest.get("trust"), dict) else {}
            restored_transport = restored_manifest.get("transport") if isinstance(restored_manifest.get("transport"), dict) else {}
            from_ver = str(entry.get("version") or "")
            entry["version"] = bak_ver
            entry["tree_sha256"] = actual_sha
            entry["trust_tier"] = str(restored_manifest.get("trust_tier") or entry.get("trust_tier") or "read")
            entry["writes_workspace"] = bool(restored_trust.get("writes_workspace", False))
            entry["transport_type"] = str(restored_transport.get("type") or entry.get("transport_type") or "")
            entry["permissions"] = _extract_permissions(restored_manifest)
            entry["pinned"] = True
            entry["pinned_version"] = bak_ver
            entry.pop("backup_version", None)
            entry.pop("backup_tree_sha256", None)
            entry.pop("backup_rel_path", None)
            entry["rolled_back_at"] = _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            _write_json_atomic(lockfile_path(cfg_dir), lock_data)
            return {
                "ok": True,
                "id": plugin_id,
                "from_version": from_ver,
                "to_version": bak_ver,
                "tree_sha256": actual_sha,
                "pinned": True,
                "code_only": True,
            }
        except Exception:
            if promoted and final_dir.exists():
                shutil.rmtree(final_dir, ignore_errors=True)
            if moved_live and prev_live_dir.exists() and not final_dir.exists():
                try:
                    os.replace(prev_live_dir, final_dir)
                except OSError:
                    preserve_tmp = True
            raise
        finally:
            if not preserve_tmp:
                shutil.rmtree(tmp_stage_root, ignore_errors=True)


def check_plugin_updates(
    *,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
    refresh_remote: bool = False,
    custom_registries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute structured update availability, permission diffs, and breaking flags for installed plugins."""
    cfg_dir = default_config_dir(config_dir)
    if refresh_remote:
        try:
            refresh_registry_cache(state_root=state_root, custom_registries=custom_registries)
        except Exception:
            pass
    lock_data = load_lockfile(cfg_dir)
    reg_cache = load_registry_cache(state_root)
    reg_entries = reg_cache.get("entries") if isinstance(reg_cache, dict) else {}
    if not isinstance(reg_entries, dict):
        reg_entries = {}

    items: list[dict[str, Any]] = []
    updates_available = 0
    safe_updates = 0
    review_required = 0

    for pid in sorted(lock_data["plugins"].keys()):
        entry = lock_data["plugins"].get(pid)
        if not isinstance(entry, dict):
            continue
        cur_ver = str(entry.get("version") or "")
        cur_sha = str(entry.get("tree_sha256") or "")
        is_dev = bool(entry.get("dev", False))
        is_local = _is_local_dir_source(entry.get("source"))
        pinned = bool(entry.get("pinned", False))
        rollback_available = bool(
            entry.get("backup_version")
            and entry.get("backup_tree_sha256")
            and entry.get("backup_rel_path")
        )
        reg_entry = reg_entries.get(pid) if isinstance(reg_entries.get(pid), dict) else None
        latest_ver = str(reg_entry.get("version") or cur_ver) if reg_entry else cur_ver
        latest_sha = str(reg_entry.get("tree_sha256") or "") if reg_entry else ""

        yanked_reason = _check_yanked_in_cache(pid, latest_ver, state_root) if reg_entry else None
        if reg_entry and reg_entry.get("status") == "yanked_security" and not yanked_reason:
            yanked_reason = str(reg_entry.get("yank_reason") or "Marked yanked_security in registry")
        escalations = detect_privilege_escalation(entry, reg_entry) if reg_entry else []
        is_breaking, _major_jump, bmeta = _is_breaking_update(entry, reg_entry)

        cur_sv = _parse_stable_semver(cur_ver)
        new_sv = _parse_stable_semver(latest_ver)
        update_available = False
        if reg_entry and not is_dev and not is_local and reg_entry.get("status") != "planned":
            if new_sv is not None and (cur_sv is None or new_sv > cur_sv):
                update_available = True
            elif new_sv is not None and cur_sv is not None and new_sv == cur_sv and latest_sha and latest_sha != cur_sha:
                update_available = True

        safe_to_auto = bool(
            update_available
            and not pinned
            and not is_dev
            and not is_local
            and not yanked_reason
            and not escalations
            and not is_breaking
        )
        if update_available and not yanked_reason:
            updates_available += 1
            if safe_to_auto:
                safe_updates += 1
            elif escalations or is_breaking:
                review_required += 1

        items.append(
            {
                "id": pid,
                "installed_version": cur_ver,
                "latest_version": latest_ver,
                "update_available": update_available,
                "safe_to_auto_update": safe_to_auto,
                "escalation_reasons": escalations,
                "breaking": is_breaking,
                "breaking_notes": bmeta["breaking_notes"],
                "auth_migration": bmeta["auth_migration"],
                "release_notes_url": bmeta["release_notes_url"],
                "pinned": pinned,
                "pinned_version": entry.get("pinned_version"),
                "is_dev": is_dev,
                "is_local_dir": is_local,
                "rollback_available": rollback_available,
                "backup_version": entry.get("backup_version"),
                "expected_tree_sha256": latest_sha or None,
                "yanked_reason": yanked_reason,
            }
        )

    return {
        "fetched_at": reg_cache.get("fetched_at") if isinstance(reg_cache, dict) else None,
        "updates_available": updates_available,
        "safe_updates": safe_updates,
        "review_required": review_required,
        "items": items,
    }


def cached_plugin_update_summary_line(
    *,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
) -> str | None:
    """Zero-network 1-line summary for `offload.py show` when cached updates exist."""
    try:
        rep = check_plugin_updates(config_dir=config_dir, state_root=state_root, refresh_remote=False)
    except Exception:
        return None
    total = int(rep.get("updates_available") or 0)
    if total <= 0:
        return None
    safe = int(rep.get("safe_updates") or 0)
    review = int(rep.get("review_required") or 0)
    review_names = [
        f"{it['id']} {it['installed_version']}->{it['latest_version']}"
        for it in rep.get("items") or []
        if it.get("update_available") and (it.get("escalation_reasons") or it.get("breaking"))
    ]
    parts = [f"{safe} safe"] if safe else []
    if review:
        detail = f": {', '.join(review_names[:2])}" if review_names else ""
        parts.append(f"{review} needs review{detail}")
    detail_str = f" ({', '.join(parts)})" if parts else ""
    return f"Plugins: {total} update(s) available{detail_str} — run `offload.py plugin check`"


def update_plugin(
    plugin_id: str | None = None,
    *,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
    approve_escalation: bool = False,
    allow_breaking: bool = False,
    refresh_remote: bool = False,
    skip_dev: bool = False,
    skip_local_dir: bool = False,
    expected_tree_sha256: str | None = None,
    dry_run: bool = False,
    custom_registries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Safely update one or all installed plugins (local directory or remote registry tarball).

    Security invariants:
    - Never silently approves privilege escalations or breaking/major updates unless explicitly allowed.
    - Respects ``yanked_security`` status AND version-level ``yanked_versions`` unconditionally.
    - Strict SemVer anti-downgrade (stable 3-part SemVer; ignores prereleases on stable channel).
    - Skips ``dev``, ``local_dir`` (when ``skip_local_dir=True``), and ``pinned`` plugins on batch updates.
    - Snapshots 1-generation rollback backup into ``plugin-backups/`` with hash pinned in ``plugins-lock.json``.
    """
    cfg_dir = default_config_dir(config_dir)
    lock_data = load_lockfile(cfg_dir)
    targets = [plugin_id] if plugin_id else sorted(lock_data["plugins"].keys())
    is_batch = plugin_id is None
    updated: list[dict[str, Any]] = []
    upgraded_details: list[dict[str, Any]] = []
    up_to_date: list[str] = []
    skipped: list[dict[str, str]] = []
    pinned_skipped: list[str] = []
    downgrades_blocked: list[dict[str, str]] = []
    breaking_blocked: list[dict[str, Any]] = []
    escalations_blocked: list[dict[str, Any]] = []
    dry_run_plan: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    if refresh_remote:
        has_remote_target = any(
            isinstance(lock_data["plugins"].get(pid), dict)
            and not (skip_dev and bool(lock_data["plugins"][pid].get("dev", False)))
            and not _is_local_dir_source(lock_data["plugins"][pid].get("source"))
            for pid in targets
        )
        if has_remote_target:
            try:
                refresh_registry_cache(
                    state_root=state_root,
                    custom_registries=custom_registries,
                )
            except Exception:
                pass

    reg_cache = load_registry_cache(state_root)
    reg_entries = reg_cache.get("entries") if isinstance(reg_cache, dict) else {}
    if not isinstance(reg_entries, dict):
        reg_entries = {}

    exp_sha_clean = str(expected_tree_sha256 or "").strip().lower() or None

    for pid in targets:
        entry = lock_data["plugins"].get(pid)
        if not isinstance(entry, dict):
            errors.append({"id": pid, "error": f"Plugin not installed: {pid}"})
            continue
        is_dev = bool(entry.get("dev", False))
        if skip_dev and is_dev:
            skipped.append({"id": pid, "reason": "dev_plugin"})
            continue
        if is_batch and bool(entry.get("pinned", False)):
            pinned_skipped.append(pid)
            skipped.append({"id": pid, "reason": "pinned"})
            continue

        old_version = str(entry.get("version") or "")
        old_sha = str(entry.get("tree_sha256") or "")
        was_pinned = bool(entry.get("pinned", False))
        src = str(entry.get("source", ""))
        is_local_dir = _is_local_dir_source(src)

        if is_local_dir:
            if skip_local_dir:
                skipped.append({"id": pid, "reason": "local_dir"})
                continue
            local_manifest: dict[str, Any] | None = None
            local_mf_path = pathlib.Path(src) / "ao-plugin.json"
            if local_mf_path.is_file():
                try:
                    raw_lm = json.loads(local_mf_path.read_text(encoding="utf-8"))
                    if isinstance(raw_lm, dict):
                        local_manifest = raw_lm
                except (OSError, json.JSONDecodeError):
                    local_manifest = None
            if local_manifest is not None:
                lm_ver = str(local_manifest.get("version") or "")
                cur_sv_l = _parse_stable_semver(old_version)
                new_sv_l = _parse_stable_semver(lm_ver)
                if cur_sv_l is not None and new_sv_l is not None and new_sv_l < cur_sv_l:
                    downgrades_blocked.append({"id": pid, "from_version": old_version, "to_version": lm_ver})
                    skipped.append({"id": pid, "reason": "downgrade_blocked"})
                    continue
                is_brk_l, maj_l, bmeta_l = _is_breaking_update(entry, local_manifest)
                if is_brk_l and not allow_breaking and not dry_run:
                    breaking_blocked.append({
                        "id": pid,
                        "from_version": old_version,
                        "to_version": lm_ver,
                        "breaking_notes": bmeta_l["breaking_notes"],
                        "auth_migration": bmeta_l["auth_migration"],
                        "major_jump": maj_l,
                    })
                    errors.append({
                        "id": pid,
                        "error": f"[PLUGIN_BREAKING_UPDATE] {pid} {old_version} -> {lm_ver} requires explicit approval (--yes).",
                    })
                    continue
            if dry_run:
                dry_run_plan.append({"id": pid, "source": src, "from_version": old_version, "action": "local_update"})
                continue
            try:
                res = install_plugin(
                    src,
                    config_dir=cfg_dir,
                    state_root=state_root,
                    dev=is_dev,
                    approve_escalation=approve_escalation,
                    expected_sha256=exp_sha_clean,
                )
                plug = res["plugin"]
                updated.append(plug)
                if plug.get("version") != old_version or plug.get("tree_sha256") != old_sha:
                    upgraded_details.append({
                        "id": pid,
                        "from_version": old_version,
                        "to_version": str(plug.get("version") or ""),
                    })
                else:
                    up_to_date.append(pid)
            except PrivilegeEscalationError as exc:
                escalations_blocked.append({
                    "id": pid,
                    "from_version": old_version,
                    "to_version": old_version,
                    "escalations": list(exc.escalations),
                })
                errors.append({"id": pid, "error": str(exc)})
            except PluginYankedError as exc:
                skipped.append({"id": pid, "reason": "yanked_security"})
                errors.append({"id": pid, "error": str(exc)})
            except PluginError as exc:
                errors.append({"id": pid, "error": str(exc)})
            continue

        # Remote registry-backed plugin update
        reg_entry = reg_entries.get(pid)
        if not isinstance(reg_entry, dict):
            errors.append({"id": pid, "error": f"Recorded source unavailable: {src}"})
            continue
        reg_ver = str(reg_entry.get("version") or "")
        yank_reason = _check_yanked_in_cache(pid, reg_ver or None, state_root)
        if yank_reason:
            skipped.append({"id": pid, "reason": "yanked_security"})
            errors.append({"id": pid, "error": f"[PLUGIN_YANKED_SECURITY] {pid}: {yank_reason}"})
            continue
        if reg_entry.get("status") == "planned":
            skipped.append({"id": pid, "reason": "planned"})
            continue

        reg_tree_sha = str(reg_entry.get("tree_sha256") or "")
        cur_sv = _parse_stable_semver(old_version)
        new_sv = _parse_stable_semver(reg_ver)

        # Reject prereleases or non-SemVer candidates on stable update channel
        if new_sv is None:
            skipped.append({"id": pid, "reason": "prerelease_or_invalid_semver"})
            continue
        if cur_sv is not None and new_sv < cur_sv:
            downgrades_blocked.append({"id": pid, "from_version": old_version, "to_version": reg_ver})
            skipped.append({"id": pid, "reason": "downgrade_blocked"})
            continue
        if cur_sv is not None and new_sv == cur_sv and (not reg_tree_sha or reg_tree_sha == old_sha):
            up_to_date.append(pid)
            continue

        if exp_sha_clean and reg_tree_sha and reg_tree_sha.lower() != exp_sha_clean:
            errors.append({
                "id": pid,
                "error": f"[TREE_SHA256_MISMATCH] Registry hash {reg_tree_sha[:12]} does not match expected {exp_sha_clean[:12]}.",
            })
            continue

        is_breaking, major_jump, bmeta = _is_breaking_update(entry, reg_entry)
        pre_escalations = detect_privilege_escalation(entry, reg_entry)

        if dry_run:
            dry_run_plan.append({
                "id": pid,
                "from_version": old_version,
                "to_version": reg_ver,
                "expected_tree_sha256": reg_tree_sha,
                "escalations": pre_escalations,
                "breaking": is_breaking,
                "breaking_notes": bmeta["breaking_notes"],
                "auth_migration": bmeta["auth_migration"],
            })
            continue

        if is_breaking and not allow_breaking:
            breaking_blocked.append({
                "id": pid,
                "from_version": old_version,
                "to_version": reg_ver,
                "breaking_notes": bmeta["breaking_notes"],
                "auth_migration": bmeta["auth_migration"],
                "major_jump": major_jump,
                "expected_tree_sha256": reg_tree_sha,
            })
            errors.append({
                "id": pid,
                "error": f"[PLUGIN_BREAKING_UPDATE] {pid} {old_version} -> {reg_ver} requires explicit approval (--yes).",
            })
            continue

        if pre_escalations and not approve_escalation:
            escalations_blocked.append({
                "id": pid,
                "from_version": old_version,
                "to_version": reg_ver,
                "escalations": pre_escalations,
                "expected_tree_sha256": reg_tree_sha,
            })
            errors.append({
                "id": pid,
                "error": f"[PRIVILEGE_ESCALATION_BLOCKED] {pid}: {'; '.join(pre_escalations)}",
            })
            continue

        # Snapshot current verified tree for 1-generation rollback before promoting new version
        installed_dir = plugins_dir(cfg_dir) / encode_plugin_id(pid)
        prev_backup_rel = str(entry.get("backup_rel_path") or "")
        backup_meta = None
        if not is_dev and installed_dir.is_dir():
            try:
                backup_meta = _snapshot_plugin_backup(
                    pid,
                    old_version,
                    installed_dir,
                    state_root,
                    expected_tree_sha256=old_sha or None,
                )
            except Exception:
                backup_meta = None

        try:
            res = install_plugin(
                pid,
                config_dir=cfg_dir,
                state_root=state_root,
                dev=is_dev,
                approve_escalation=approve_escalation,
                expected_sha256=exp_sha_clean,
            )
            plug = res["plugin"]
            if backup_meta or was_pinned:
                guard = lockfile_path(cfg_dir).with_suffix(".lock")
                with platform_io.file_lock(guard):
                    fresh_lock = load_lockfile(cfg_dir)
                    new_ent = fresh_lock["plugins"].get(pid)
                    if isinstance(new_ent, dict):
                        if backup_meta:
                            new_ent.update(backup_meta)
                        if was_pinned:
                            new_ent["pinned"] = True
                            new_ent["pinned_version"] = str(plug.get("version") or reg_ver)
                        _write_json_atomic(lockfile_path(cfg_dir), fresh_lock)
            if backup_meta:
                _prune_old_plugin_backups(pid, backup_meta["backup_rel_path"], state_root)
            updated.append(plug)
            upgraded_details.append({
                "id": pid,
                "from_version": old_version,
                "to_version": str(plug.get("version") or reg_ver),
                "rollback_available": bool(backup_meta),
            })
        except (PrivilegeEscalationError, PluginYankedError, PluginError) as exc:
            # Clean up unused newly staged backup without touching prior generation
            if backup_meta and backup_meta.get("backup_rel_path") != prev_backup_rel:
                unused_dir = plugin_backups_dir(state_root) / pathlib.Path(*pathlib.PurePosixPath(backup_meta["backup_rel_path"]).parts)
                if unused_dir.is_dir() and not unused_dir.is_symlink():
                    shutil.rmtree(unused_dir, ignore_errors=True)
            if isinstance(exc, PrivilegeEscalationError):
                escalations_blocked.append({
                    "id": pid,
                    "from_version": old_version,
                    "to_version": reg_ver,
                    "escalations": list(exc.escalations),
                    "expected_tree_sha256": reg_tree_sha,
                })
            elif isinstance(exc, PluginYankedError):
                skipped.append({"id": pid, "reason": "yanked_security"})
            errors.append({"id": pid, "error": str(exc)})

    return {
        "ok": len(errors) == 0,
        "updated": updated,
        "upgraded_details": upgraded_details,
        "up_to_date": up_to_date,
        "skipped": skipped,
        "pinned_skipped": pinned_skipped,
        "downgrades_blocked": downgrades_blocked,
        "breaking_blocked": breaking_blocked,
        "escalations_blocked": escalations_blocked,
        "dry_run_plan": dry_run_plan,
        "errors": errors,
    }


def _find_dangling_config_refs(plugin_id: str, user_config: dict[str, Any] | None) -> list[str]:
    if not isinstance(user_config, dict):
        return []
    encoded = encode_plugin_id(plugin_id)
    needles = {plugin_id, f"plugin:{plugin_id}", f"plugin:{encoded}"}
    warnings: list[str] = []

    def _matches(val: Any) -> bool:
        if not isinstance(val, str):
            return False
        return any(val == n or val.startswith(f"{n}/") or val.startswith(f"{n}:") for n in needles)

    if _matches(user_config.get("default_backend")):
        warnings.append(f"config.default_backend references removed plugin {plugin_id}")

    role_pool = user_config.get("role_pool")
    if isinstance(role_pool, dict):
        for role_name, members in role_pool.items():
            if isinstance(members, list):
                for m in members:
                    if _matches(m) or (isinstance(m, dict) and (_matches(m.get("backend")) or _matches(m.get("plugin")))):
                        warnings.append(f"config.role_pool.{role_name} references removed plugin {plugin_id}")
                        break

    for section in ("role_bindings", "aliases"):
        mapping = user_config.get(section)
        if isinstance(mapping, dict):
            for k, v in mapping.items():
                if _matches(v):
                    warnings.append(f"config.{section}.{k} references removed plugin {plugin_id}")

    return warnings


def remove_plugin(
    plugin_id: str,
    *,
    purge_data: bool = False,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
    user_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Remove an installed external plugin, warning on dangling bindings and preserving data unless --purge-data."""
    if not validate_plugin_id(plugin_id):
        raise PluginValidationError(f"Invalid plugin ID: {plugin_id!r}")
    if plugin_id.startswith("builtin/"):
        raise PluginValidationError(
            f"Built-in plugin {plugin_id} cannot be removed; disable it with `offload.py plugin off {plugin_id}`."
        )

    cfg_dir = default_config_dir(config_dir)
    lock_guard = cfg_dir / ".plugins-lock.lock"
    removed_dir = False
    purged_data_path: str | None = None
    preserved_data_path: str | None = None

    with platform_io.file_lock(lock_guard):
        lock_data = load_lockfile(cfg_dir)
        entry = lock_data["plugins"].pop(plugin_id, None)
        if entry is None:
            raise PluginValidationError(f"Plugin is not installed: {plugin_id}")

        install_path = _resolve_contained_install_path(cfg_dir, plugin_id, entry.get("install_path"))
        if install_path.exists():
            shutil.rmtree(install_path)
            removed_dir = True

        _write_json_atomic(lockfile_path(cfg_dir), lock_data, private=True)

        st = load_plugins_state(cfg_dir)
        changed = False
        for key in ("disabled", "enabled"):
            if plugin_id in st[key]:
                st[key] = [x for x in st[key] if x != plugin_id]
                changed = True
        if plugin_id not in st["user_removed"]:
            st["user_removed"] = sorted(set(st["user_removed"]) | {plugin_id})
            changed = True
        if changed:
            _write_json_atomic(state_file_path(cfg_dir), st, private=True)

    data_path = plugin_data_dir(plugin_id, state_root)
    if data_path.exists():
        if purge_data:
            shutil.rmtree(data_path)
            purged_data_path = str(data_path)
        else:
            preserved_data_path = str(data_path)

    warnings = _find_dangling_config_refs(plugin_id, user_config)
    return {
        "ok": True,
        "id": plugin_id,
        "removed_dir": removed_dir,
        "purged_data_path": purged_data_path,
        "preserved_data_path": preserved_data_path,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Toggles, presets, discovery, search, info & dump
# ---------------------------------------------------------------------------


def set_plugin_enabled(
    plugin_id: str,
    enabled: bool,
    *,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    if not validate_plugin_id(plugin_id):
        raise PluginValidationError(f"Invalid plugin ID: {plugin_id!r}")
    cfg_dir = default_config_dir(config_dir)
    builtins = load_builtin_plugins(repo_root)
    lock_data = load_lockfile(cfg_dir)

    is_builtin = plugin_id in builtins
    is_installed = plugin_id in lock_data["plugins"]
    if not is_builtin and not is_installed:
        raise PluginValidationError(f"Plugin not found (neither built-in nor installed): {plugin_id}")

    if enabled and is_installed:
        # Verify integrity & yank status before re-enabling an external plugin
        verify_plugin_on_exec(plugin_id, config_dir=cfg_dir, state_root=state_root)

    with platform_io.file_lock(cfg_dir / ".plugins-lock.lock"):
        st = load_plugins_state(cfg_dir)
        disabled = set(st["disabled"])
        if enabled:
            disabled.discard(plugin_id)
        else:
            disabled.add(plugin_id)
        st["disabled"] = sorted(disabled)
        _write_json_atomic(state_file_path(cfg_dir), st, private=True)

    return {"ok": True, "id": plugin_id, "enabled": enabled}


def apply_preset(
    preset: str,
    *,
    config_dir: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    if preset not in VALID_PRESETS:
        raise PluginValidationError(f"Unknown preset {preset!r}; choose from {sorted(VALID_PRESETS)}")
    cfg_dir = default_config_dir(config_dir)
    builtins = load_builtin_plugins(repo_root)
    builtin_roles = {pid for pid, item in builtins.items() if item.get("kind") == "role"}

    with platform_io.file_lock(cfg_dir / ".plugins-lock.lock"):
        st = load_plugins_state(cfg_dir)
        disabled = {pid for pid in st["disabled"] if pid not in builtin_roles}
        if preset == "minimal":
            disabled.update(builtin_roles - MINIMAL_PRESET_ROLES)
        elif preset == "essentials":
            disabled.update(builtin_roles - ESSENTIALS_PRESET_ROLES)
        # preset == "all" enables all built-in roles (and keeps external disabled choices untouched unless cleared)
        st["preset"] = preset
        st["disabled"] = sorted(disabled)
        _write_json_atomic(state_file_path(cfg_dir), st, private=True)

    return {
        "ok": True,
        "preset": preset,
        "disabled": st["disabled"],
    }


def list_plugins(
    *,
    installed_only: bool = False,
    builtin_only: bool = False,
    kind: str | None = None,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> list[dict[str, Any]]:
    cfg_dir = default_config_dir(config_dir)
    builtins = load_builtin_plugins(repo_root)
    lock_data = load_lockfile(cfg_dir)
    st = load_plugins_state(cfg_dir)
    disabled = set(st["disabled"])
    cache = load_registry_cache(state_root)

    rows: list[dict[str, Any]] = []
    if not installed_only:
        for pid in sorted(builtins):
            item = dict(builtins[pid])
            item["installed"] = True
            item["enabled"] = pid not in disabled
            item["origin"] = "builtin"
            item["default_install"] = True
            item["removable"] = False
            rows.append(item)

    if not builtin_only:
        for pid in sorted(lock_data["plugins"]):
            entry = lock_data["plugins"][pid]
            inst_path = pathlib.Path(str(entry.get("install_path", "")))
            manifest = _read_json_file(inst_path / "ao-plugin.json", {}) if inst_path.is_dir() else {}
            reg_entry = cache["entries"].get(pid, {})
            row = {
                "id": pid,
                "version": entry.get("version"),
                "kind": entry.get("kind") or manifest.get("kind"),
                "subtype": entry.get("subtype") or manifest.get("subtype"),
                "origin": entry.get("origin", "external"),
                "trust_tier": entry.get("trust_tier"),
                "billing_hint": manifest.get("billing_hint") or reg_entry.get("billing_hint"),
                "transport_type": entry.get("transport_type"),
                "provides": manifest.get("provides") or reg_entry.get("provides") or [],
                "default_install": bool(manifest.get("default_install", reg_entry.get("default_install", False))),
                "removable": bool(manifest.get("removable", reg_entry.get("removable", True))),
                "name": manifest.get("name") or {"en": pid},
                "summary": manifest.get("summary") or {"en": ""},
                "installed": True,
                "enabled": pid not in disabled,
                "status": reg_entry.get("status", "stable"),
                "tree_sha256": entry.get("tree_sha256"),
            }
            rows.append(row)

    if kind:
        rows = [r for r in rows if r.get("kind") == kind]
    return rows


def _load_default_optional_manifests(repo_root: str | pathlib.Path | None = None) -> list[dict[str, Any]]:
    """Collect registry entries marked `default_install: true` from official registry manifests."""
    root = pathlib.Path(repo_root).resolve() if repo_root else pathlib.Path(__file__).resolve().parent.parent
    official_dir = root / "registry" / "plugins" / "official"
    out: list[dict[str, Any]] = []
    if not official_dir.is_dir():
        return out
    for mf in sorted(official_dir.glob("*.json")):
        data = _read_json_file(mf, {})
        if isinstance(data, dict) and data.get("default_install") is True and data.get("id"):
            out.append(data)
    return out


def reconcile_default_optional_plugins(
    *,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
    local_sources: dict[str, str | pathlib.Path] | None = None,
    no_default_plugins: bool = False,
) -> dict[str, Any]:
    """Install default-optional plugins unless already installed, opted out, or user-removed."""
    if no_default_plugins:
        return {"ok": True, "installed": [], "skipped": ["opted_out"], "warnings": []}

    cfg_dir = default_config_dir(config_dir)
    root = pathlib.Path(repo_root).resolve() if repo_root else pathlib.Path(__file__).resolve().parent.parent
    lock_data = load_lockfile(cfg_dir)
    st = load_plugins_state(cfg_dir)
    user_removed = set(st.get("user_removed") or [])

    installed_now: list[str] = []
    skipped: list[str] = []
    warnings: list[str] = []

    candidates = _load_default_optional_manifests(root)
    if local_sources:
        known_ids = {str(c.get("id")) for c in candidates}
        for pid in sorted(local_sources):
            if pid not in known_ids:
                candidates.append({"id": pid, "default_install": True, "removable": True})

    for entry in candidates:
        pid = str(entry.get("id") or "").strip()
        if not pid:
            continue
        if pid in lock_data.get("plugins", {}):
            skipped.append(f"{pid}:already_installed")
            continue
        if pid in user_removed:
            skipped.append(f"{pid}:user_removed")
            continue

        slug = pid.split("/", 1)[-1]
        src: str | pathlib.Path | None = None
        if local_sources and pid in local_sources:
            cand_path = pathlib.Path(local_sources[pid]).expanduser()
            if (cand_path / "ao-plugin.json").is_file():
                src = cand_path
        if src is None:
            sibling = root.parent / "agent-offload-plugins" / "plugins" / slug
            if (sibling / "ao-plugin.json").is_file():
                src = sibling

        try:
            if src is not None:
                install_plugin(str(src), config_dir=cfg_dir, state_root=state_root)
            else:
                if os.environ.get("OFFLOAD_OFFLINE", "").strip().lower() in ("1", "true", "yes"):
                    warnings.append(f"{pid}: skipped while OFFLOAD_OFFLINE=1")
                    skipped.append(f"{pid}:offline")
                    continue
                install_plugin(pid, config_dir=cfg_dir, state_root=state_root)
            installed_now.append(pid)
        except Exception as exc:
            warnings.append(f"{pid}: {exc}")
            skipped.append(f"{pid}:unavailable")

    return {
        "ok": True,
        "installed": installed_now,
        "skipped": skipped,
        "warnings": warnings,
    }


def search_plugins(
    query: str = "",
    *,
    kind: str | None = None,
    billing: str | None = None,
    trust: str | None = None,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> list[dict[str, Any]]:
    builtins = load_builtin_plugins(repo_root)
    cache = load_registry_cache(state_root)
    lock_data = load_lockfile(config_dir)
    combined: dict[str, dict[str, Any]] = dict(builtins)
    for pid, entry in cache["entries"].items():
        if pid not in combined:
            combined[pid] = dict(entry)

    q = query.strip().lower()
    matches: list[dict[str, Any]] = []
    for pid in sorted(combined):
        item = dict(combined[pid])
        if kind and item.get("kind") != kind:
            continue
        if billing and item.get("billing_hint") != billing:
            continue
        if trust and item.get("trust_tier") != trust:
            continue
        if q:
            haystack = " ".join([
                pid,
                str(resolve_localized(item.get("name"), "en")[0]),
                str(resolve_localized(item.get("name"), "zh")[0]),
                str(resolve_localized(item.get("summary"), "en")[0]),
                str(resolve_localized(item.get("summary"), "zh")[0]),
                " ".join(str(t) for t in (item.get("tags") or [])),
            ]).lower()
            if q not in haystack:
                continue
        item["installed"] = pid in builtins or pid in lock_data["plugins"]
        matches.append(item)
    return matches


def get_plugin_info(
    plugin_id: str,
    *,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    if not validate_plugin_id(plugin_id):
        raise PluginValidationError(f"Invalid plugin ID: {plugin_id!r}")
    cfg_dir = default_config_dir(config_dir)
    builtins = load_builtin_plugins(repo_root)
    lock_data = load_lockfile(cfg_dir)
    st = load_plugins_state(cfg_dir)
    cache = load_registry_cache(state_root)

    if plugin_id in lock_data["plugins"]:
        entry = lock_data["plugins"][plugin_id]
        inst_path = pathlib.Path(str(entry.get("install_path", "")))
        manifest = _read_json_file(inst_path / "ao-plugin.json", {}) if inst_path.is_dir() else {}
        return {
            "id": plugin_id,
            "installed": True,
            "enabled": plugin_id not in st["disabled"],
            "origin": entry.get("origin"),
            "lock": entry,
            "manifest": manifest,
            "registry": cache["entries"].get(plugin_id),
        }
    if plugin_id in builtins:
        return {
            "id": plugin_id,
            "installed": True,
            "enabled": plugin_id not in st["disabled"],
            "origin": "builtin",
            "manifest": builtins[plugin_id],
            "registry": cache["entries"].get(plugin_id),
        }
    if plugin_id in cache["entries"]:
        return {
            "id": plugin_id,
            "installed": False,
            "enabled": False,
            "origin": plugin_id.split("/", 1)[0],
            "registry": cache["entries"][plugin_id],
        }
    raise PluginValidationError(f"Plugin not found: {plugin_id}")


def dump_plugins(
    *,
    config_dir: str | pathlib.Path | None = None,
    state_root: str | pathlib.Path | None = None,
    repo_root: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Emit full diagnostic dump: layered origins, SHA-256 verification, cache age & effective permissions."""
    cfg_dir = default_config_dir(config_dir)
    builtins = load_builtin_plugins(repo_root)
    lock_data = load_lockfile(cfg_dir)
    st = load_plugins_state(cfg_dir)
    disabled = set(st["disabled"])
    cache = load_registry_cache(state_root)

    entries: list[dict[str, Any]] = []
    for pid in sorted(builtins):
        b = builtins[pid]
        entries.append({
            "id": pid,
            "origin": "builtin",
            "kind": b.get("kind"),
            "version": b.get("version"),
            "enabled": pid not in disabled,
            "health": "ready" if pid not in disabled else "disabled",
            "trust_tier": b.get("trust_tier"),
            "tree_sha256": None,
            "permissions": _extract_permissions(b),
        })

    for pid in sorted(lock_data["plugins"]):
        entry = lock_data["plugins"][pid]
        health = "ready"
        detail: str | None = None
        try:
            verify_plugin_on_exec(pid, config_dir=cfg_dir, state_root=state_root)
            reg_entry = cache["entries"].get(pid, {})
            if reg_entry.get("status") == "deprecated":
                health = "deprecated"
                detail = reg_entry.get("replaced_by")
            elif pid in disabled:
                health = "disabled"
        except PluginYankedError as exc:
            health = "yanked"
            detail = str(exc)
        except PluginTamperedError as exc:
            health = "hash_mismatch"
            detail = str(exc)
        except PluginError as exc:
            health = "error"
            detail = str(exc)

        entries.append({
            "id": pid,
            "origin": entry.get("origin", "external"),
            "kind": entry.get("kind"),
            "version": entry.get("version"),
            "enabled": pid not in disabled,
            "health": health,
            "health_detail": detail,
            "trust_tier": entry.get("trust_tier"),
            "transport_type": entry.get("transport_type"),
            "tree_sha256": entry.get("tree_sha256"),
            "install_path": entry.get("install_path"),
            "permissions": entry.get("permissions"),
        })

    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "config_dir": str(cfg_dir),
        "lockfile": str(lockfile_path(cfg_dir)),
        "preset": st.get("preset", "essentials"),
        "precedence": list(resolve_precedence_order()),
        "registry_cache": {
            "path": cache["path"],
            "exists": cache["exists"],
            "fetched_at": cache["fetched_at"],
            "age_seconds": _cache_age_seconds(cache["fetched_at"]),
            "entry_count": len(cache["entries"]),
        },
        "plugins": entries,
    }
