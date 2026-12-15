#!/usr/bin/env python3
"""Standalone zero-trust PreToolUse guard policy store for agent-offload.

Stored independently from worker bindings (`config.json`) and SHA-256 project
scene trust (`trusted_project_scenes`), in user-owned
`~/.config/agent-offload/guard_policy.json` (overridable via
`AGENT_OFFLOAD_GUARD_POLICY`).

Security invariants:
- Zero-trust: NEVER loads or trusts policy files from inside a target repo.
- Hard safety floor: policy profiles tune soft context-rot / edit-burst nudges
  and optional non-explore clean-context frontier subagents (`allow_frontier_subagent`,
  overridable via `AGENT_OFFLOAD_ALLOW_FRONTIER_SUBAGENT`); they can NEVER disable
  explore/research frontier-subagent blocking, sensitive credential path blocks,
  or `AGENT_OFFLOAD_STRICT=1` hard enforcement.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
from typing import Any

import platform_io

POLICY_SCHEMA_VERSION = 1
VALID_PROFILES: tuple[str, ...] = ("balanced", "prose", "bypass", "permissive-read")
VALID_DISPATCH_MODES: tuple[str, ...] = ("external", "native", "hybrid")
_DISPATCH_CAPABILITY_MATRIX: dict[str, dict[str, str]] = {
    "external": {"read_target": "external", "write_target": "external", "council_target": "external"},
    "native": {"read_target": "native", "write_target": "brain", "council_target": "none"},
    "hybrid": {"read_target": "native", "write_target": "external", "council_target": "external"},
}
_FLAGSHIP_MODEL_TOKEN_RE = re.compile(r"(?:^|[-_./:\s])(?:opus|sonnet|pro)(?:$|[-_./:\s0-9])", re.IGNORECASE)
_DEFAULT_ALLOW_FRONTIER_BY_PROFILE: dict[str, bool] = {
    "balanced": False,
    "prose": True,
    "bypass": True,
    "permissive-read": False,
}
DEFAULT_POLICY_PATH = pathlib.Path.home() / ".config" / "agent-offload" / "guard_policy.json"


def normalize_dispatch_mode(mode: Any, default: str = "external") -> str:
    val = str(mode or "").strip().lower()
    if not val:
        return default
    if val not in VALID_DISPATCH_MODES:
        raise ValueError(f"Unsupported dispatch mode {mode!r}; expected one of {', '.join(VALID_DISPATCH_MODES)}.")
    return val


def resolve_capability_targets(dispatch_mode: str) -> dict[str, str]:
    mode = normalize_dispatch_mode(dispatch_mode, default="external")
    return dict(_DISPATCH_CAPABILITY_MATRIX[mode])


def is_flagship_model_token(model: str) -> bool:
    norm = str(model or "").strip().lower()
    if not norm or norm == "inherit":
        return True
    return bool(_FLAGSHIP_MODEL_TOKEN_RE.search(norm))


def normalize_cheap_subagent_models(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        cleaned = item.strip().lower()
        if not cleaned or len(cleaned) > 120 or is_flagship_model_token(cleaned):
            continue
        if cleaned not in out:
            out.append(cleaned)
    return out


def resolve_policy_path(policy_path: str | pathlib.Path | None = None) -> pathlib.Path:
    """Return the active user-owned guard_policy.json path."""
    if policy_path is not None:
        return pathlib.Path(policy_path).expanduser()
    env_override = os.environ.get("AGENT_OFFLOAD_GUARD_POLICY", "").strip()
    if env_override:
        return pathlib.Path(env_override).expanduser()
    return DEFAULT_POLICY_PATH


def normalize_profile(raw: str | None, *, default: str = "balanced") -> str:
    """Validate and normalize a guard profile name."""
    val = str(raw or "").strip().lower()
    if not val:
        return default
    if val not in VALID_PROFILES:
        choices = ", ".join(VALID_PROFILES)
        raise ValueError(f"Invalid guard policy profile {raw!r}. Expected one of: {choices}")
    return val


def _canonical_path(raw: str | pathlib.Path) -> str:
    p = pathlib.Path(str(raw)).expanduser()
    try:
        return str(p.resolve())
    except OSError:
        return os.path.abspath(str(p))


def _norm_slash(raw: str) -> str:
    s = str(raw or "").replace("\\", "/")
    if s.startswith("//"):
        return "//" + re.sub(r"/+", "/", s[2:])
    return re.sub(r"/+", "/", s)


def _normalize_globs(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        text = _norm_slash(str(item or "").strip())
        while text.startswith("./"):
            text = text[2:]
        text = text.lstrip("/")
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _compile_glob(pattern: str) -> re.Pattern[str]:
    """Compile a POSIX glob pattern with full `**` support (Python 3.11+ portable)."""
    pat = _norm_slash(pattern.strip())
    while pat.startswith("./"):
        pat = pat[2:]
    pat = pat.lstrip("/")
    i = 0
    n = len(pat)
    chunks: list[str] = ["^"]
    while i < n:
        ch = pat[i]
        if ch == "*":
            if i + 1 < n and pat[i + 1] == "*":
                # Handle `**/` (zero or more directory segments) vs trailing `**`
                if i + 2 < n and pat[i + 2] == "/":
                    chunks.append("(?:.*/)?")
                    i += 3
                else:
                    chunks.append(".*")
                    i += 2
            else:
                chunks.append("[^/]*")
                i += 1
        elif ch == "?":
            chunks.append("[^/]")
            i += 1
        elif ch == "[":
            j = i + 1
            if j < n and pat[j] in ("!", "^"):
                j += 1
            if j < n and pat[j] == "]":
                j += 1
            while j < n and pat[j] != "]":
                j += 1
            if j >= n:
                chunks.append(r"\[")
                i += 1
            else:
                inner = pat[i + 1 : j].replace("\\", "\\\\")
                if inner.startswith("!"):
                    inner = "^" + inner[1:]
                elif inner.startswith("^"):
                    # POSIX globs only negate with `!`; a literal leading `^`
                    # inside `[...]` must be escaped, not treated as negation.
                    inner = r"\^" + inner[1:]
                chunks.append("[" + inner + "]")
                i = j + 1
        else:
            chunks.append(re.escape(ch))
            i += 1
    chunks.append("$")
    try:
        return re.compile("".join(chunks))
    except re.error:
        # Malformed glob (e.g. invalid range `[z-a]`) must never crash the guard.
        return re.compile("^" + re.escape(pat) + "$")


def matches_any_glob(rel_path: str, globs: list[str]) -> bool:
    """Return True if workspace-relative POSIX `rel_path` matches any glob."""
    if not rel_path or not globs:
        return False
    norm = _norm_slash(rel_path).lstrip("/")
    while norm.startswith("./"):
        norm = norm[2:]
    basename = norm.rsplit("/", 1)[-1]
    for pat in globs:
        if not pat:
            continue
        regex = _compile_glob(pat)
        if regex.match(norm):
            return True
        if "/" not in pat and regex.match(basename):
            return True
    return False


def _sanitize_rule_block(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"profile": "balanced", "exempt_read_globs": [], "exempt_edit_globs": []}
    try:
        profile = normalize_profile(raw.get("profile"), default="balanced")
    except ValueError:
        profile = "balanced"
    out: dict[str, Any] = {
        "profile": profile,
        "exempt_read_globs": _normalize_globs(raw.get("exempt_read_globs")),
        "exempt_edit_globs": _normalize_globs(raw.get("exempt_edit_globs")),
    }
    for int_key in ("prose_burst_bytes", "prose_burst_files", "large_prose_bytes"):
        val = raw.get(int_key)
        if isinstance(val, int) and not isinstance(val, bool) and val > 0:
            out[int_key] = val
    raw_frontier = raw.get("allow_frontier_subagent")
    if isinstance(raw_frontier, bool):
        out["allow_frontier_subagent"] = raw_frontier
    raw_dispatch = raw.get("dispatch_mode")
    if isinstance(raw_dispatch, str) and raw_dispatch.strip().lower() in VALID_DISPATCH_MODES:
        out["dispatch_mode"] = raw_dispatch.strip().lower()
    raw_cheap = normalize_cheap_subagent_models(raw.get("allowed_cheap_subagent_models"))
    if raw_cheap:
        out["allowed_cheap_subagent_models"] = raw_cheap
    return out


def load_guard_policy(policy_path: str | pathlib.Path | None = None) -> dict[str, Any]:
    """Load standalone guard policy JSON safely (fail-open to balanced defaults)."""
    path = resolve_policy_path(policy_path)
    empty: dict[str, Any] = {
        "version": POLICY_SCHEMA_VERSION,
        "default": {"profile": "balanced", "exempt_read_globs": [], "exempt_edit_globs": []},
        "workspaces": {},
    }
    if not path.exists() or not path.is_file():
        return empty
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return empty
    if not isinstance(raw, dict):
        return empty

    default_block = _sanitize_rule_block(raw.get("default"))
    ws_out: dict[str, dict[str, Any]] = {}
    raw_ws = raw.get("workspaces")
    if isinstance(raw_ws, dict):
        for k, v in raw_ws.items():
            if not isinstance(k, str) or not k.strip() or not isinstance(v, dict):
                continue
            canon = _canonical_path(k.strip())
            ws_out[canon] = _sanitize_rule_block(v)
    return {
        "version": POLICY_SCHEMA_VERSION,
        "default": default_block,
        "workspaces": ws_out,
    }


def save_guard_policy(
    data: dict[str, Any],
    policy_path: str | pathlib.Path | None = None,
) -> pathlib.Path:
    """Atomically save standalone guard_policy.json with private permissions."""
    path = resolve_policy_path(policy_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    clean = {
        "version": POLICY_SCHEMA_VERSION,
        "default": _sanitize_rule_block(data.get("default")),
        "workspaces": {
            _canonical_path(k): _sanitize_rule_block(v)
            for k, v in (data.get("workspaces") or {}).items()
            if isinstance(k, str) and k.strip() and isinstance(v, dict)
        },
    }
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    platform_io.atomic_replace(tmp, path)
    return path


def _path_is_under(target_canon: str, root_canon: str) -> tuple[bool, str]:
    """Return (is_under, relative_posix_path) using canonical path comparison."""
    t_norm = _norm_slash(target_canon).rstrip("/")
    r_norm = _norm_slash(root_canon).rstrip("/")
    if not r_norm:
        return False, ""
    if os.name == "nt":
        t_cmp, r_cmp = t_norm.lower(), r_norm.lower()
    else:
        t_cmp, r_cmp = t_norm, r_norm
    if t_cmp == r_cmp:
        return True, "."
    prefix = r_cmp + "/"
    if t_cmp.startswith(prefix):
        return True, t_norm[len(r_norm) + 1 :]
    return False, ""


def resolve_effective_policy(
    target_path: str | pathlib.Path | None = None,
    *,
    cwd: str | pathlib.Path | None = None,
    policy: dict[str, Any] | None = None,
    policy_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Resolve the active independent guard policy for `target_path` / `cwd`.

    Precedence:
    1. `AGENT_OFFLOAD_GUARD_PROFILE` env var overrides `profile` only.
    2. Deepest matching workspace entry in `guard_policy.json`.
    3. `default` entry in `guard_policy.json` (fallback: `balanced`).
    """
    loaded = policy if isinstance(policy, dict) else load_guard_policy(policy_path)
    default_rule = _sanitize_rule_block(loaded.get("default"))
    workspaces = loaded.get("workspaces") if isinstance(loaded.get("workspaces"), dict) else {}

    probe_raw: str | None = None
    if target_path:
        tp = pathlib.Path(str(target_path)).expanduser()
        if not tp.is_absolute() and cwd:
            tp = pathlib.Path(str(cwd)).expanduser() / tp
        probe_raw = _canonical_path(tp)
    elif cwd:
        probe_raw = _canonical_path(cwd)

    matched_ws: str | None = None
    rel_path = ""
    matched_rule: dict[str, Any] | None = None
    best_len = -1

    if probe_raw:
        for ws_root, rule in workspaces.items():
            if not isinstance(ws_root, str) or not isinstance(rule, dict):
                continue
            ws_canon = _canonical_path(ws_root)
            under, rel = _path_is_under(probe_raw, ws_canon)
            if under and len(ws_canon) > best_len:
                best_len = len(ws_canon)
                matched_ws = ws_canon
                rel_path = rel
                matched_rule = _sanitize_rule_block(rule)

    if matched_rule is not None:
        effective = dict(matched_rule)
        # Merge default globs if workspace did not specify them? Keep workspace explicit + additive with default.
        eff_read = list(default_rule["exempt_read_globs"])
        for g in matched_rule["exempt_read_globs"]:
            if g not in eff_read:
                eff_read.append(g)
        eff_edit = list(default_rule["exempt_edit_globs"])
        for g in matched_rule["exempt_edit_globs"]:
            if g not in eff_edit:
                eff_edit.append(g)
        effective["exempt_read_globs"] = eff_read
        effective["exempt_edit_globs"] = eff_edit
        if "dispatch_mode" not in matched_rule and "dispatch_mode" in default_rule:
            effective["dispatch_mode"] = default_rule["dispatch_mode"]
        eff_cheap = list(default_rule.get("allowed_cheap_subagent_models") or [])
        for m in matched_rule.get("allowed_cheap_subagent_models") or []:
            if m not in eff_cheap:
                eff_cheap.append(m)
        if eff_cheap:
            effective["allowed_cheap_subagent_models"] = eff_cheap
        source = "workspace"
    else:
        effective = dict(default_rule)
        source = "default"
        if probe_raw and cwd:
            under, rel = _path_is_under(probe_raw, _canonical_path(cwd))
            if under:
                rel_path = rel

    env_profile = os.environ.get("AGENT_OFFLOAD_GUARD_PROFILE", "").strip().lower()
    if env_profile in VALID_PROFILES:
        effective["profile"] = env_profile
        source = f"env:{env_profile}" + (f"+{source}" if matched_ws else "")

    env_frontier = os.environ.get("AGENT_OFFLOAD_ALLOW_FRONTIER_SUBAGENT", "").strip().lower()
    if env_frontier in ("1", "true", "on", "yes"):
        effective["allow_frontier_subagent"] = True
    elif env_frontier in ("0", "false", "off", "no"):
        effective["allow_frontier_subagent"] = False
    elif not isinstance(effective.get("allow_frontier_subagent"), bool):
        effective["allow_frontier_subagent"] = _DEFAULT_ALLOW_FRONTIER_BY_PROFILE.get(
            str(effective.get("profile") or "balanced"), False
        )

    env_dispatch = os.environ.get("AGENT_OFFLOAD_DISPATCH_MODE", "").strip().lower()
    if env_dispatch in VALID_DISPATCH_MODES:
        dispatch_mode = env_dispatch
    else:
        dispatch_mode = normalize_dispatch_mode(effective.get("dispatch_mode"), default="external")
    effective["dispatch_mode"] = dispatch_mode
    effective.update(resolve_capability_targets(dispatch_mode))
    effective["allowed_cheap_subagent_models"] = normalize_cheap_subagent_models(
        effective.get("allowed_cheap_subagent_models")
    )

    effective["matched_workspace"] = matched_ws
    effective["relative_path"] = rel_path
    effective["source"] = source
    effective["policy_path"] = str(resolve_policy_path(policy_path))
    return effective


def set_workspace_policy(
    workspace: str | pathlib.Path | None = None,
    *,
    profile: str | None = None,
    exempt_read_globs: list[str] | None = None,
    exempt_edit_globs: list[str] | None = None,
    allow_frontier_subagent: bool | None = None,
    dispatch_mode: str | None = None,
    allowed_cheap_subagent_models: list[str] | None = None,
    is_default: bool = False,
    policy_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Create or update an independent default or per-workspace guard policy."""
    data = load_guard_policy(policy_path)
    if is_default:
        cur = _sanitize_rule_block(data.get("default"))
        if profile is not None:
            cur["profile"] = normalize_profile(profile)
        if exempt_read_globs is not None:
            cur["exempt_read_globs"] = _normalize_globs(exempt_read_globs)
        if exempt_edit_globs is not None:
            cur["exempt_edit_globs"] = _normalize_globs(exempt_edit_globs)
        if allow_frontier_subagent is not None:
            cur["allow_frontier_subagent"] = bool(allow_frontier_subagent)
        if dispatch_mode is not None:
            cur["dispatch_mode"] = normalize_dispatch_mode(dispatch_mode)
        if allowed_cheap_subagent_models is not None:
            cleaned_models = normalize_cheap_subagent_models(allowed_cheap_subagent_models)
            if cleaned_models:
                cur["allowed_cheap_subagent_models"] = cleaned_models
            else:
                cur.pop("allowed_cheap_subagent_models", None)
        data["default"] = cur
        saved = save_guard_policy(data, policy_path)
        return {"scope": "default", "rule": cur, "policy_path": str(saved)}

    if not workspace:
        raise ValueError("Workspace path is required unless `is_default=True`.")
    canon = _canonical_path(workspace)
    ws_map = data.get("workspaces") if isinstance(data.get("workspaces"), dict) else {}
    cur = _sanitize_rule_block(ws_map.get(canon))
    if profile is not None:
        cur["profile"] = normalize_profile(profile)
    if exempt_read_globs is not None:
        cur["exempt_read_globs"] = _normalize_globs(exempt_read_globs)
    if exempt_edit_globs is not None:
        cur["exempt_edit_globs"] = _normalize_globs(exempt_edit_globs)
    if allow_frontier_subagent is not None:
        cur["allow_frontier_subagent"] = bool(allow_frontier_subagent)
    if dispatch_mode is not None:
        cur["dispatch_mode"] = normalize_dispatch_mode(dispatch_mode)
    if allowed_cheap_subagent_models is not None:
        cleaned_models = normalize_cheap_subagent_models(allowed_cheap_subagent_models)
        if cleaned_models:
            cur["allowed_cheap_subagent_models"] = cleaned_models
        else:
            cur.pop("allowed_cheap_subagent_models", None)
    ws_map[canon] = cur
    data["workspaces"] = ws_map
    saved = save_guard_policy(data, policy_path)
    return {"scope": "workspace", "workspace": canon, "rule": cur, "policy_path": str(saved)}


def clear_workspace_policy(
    workspace: str | pathlib.Path | None = None,
    *,
    is_default: bool = False,
    policy_path: str | pathlib.Path | None = None,
) -> dict[str, Any]:
    """Reset default policy to balanced or remove a workspace guard policy entry."""
    data = load_guard_policy(policy_path)
    if is_default:
        data["default"] = {"profile": "balanced", "exempt_read_globs": [], "exempt_edit_globs": []}
        saved = save_guard_policy(data, policy_path)
        return {"scope": "default", "removed": True, "policy_path": str(saved)}

    if not workspace:
        raise ValueError("Workspace path is required unless `is_default=True`.")
    canon = _canonical_path(workspace)
    ws_map = data.get("workspaces") if isinstance(data.get("workspaces"), dict) else {}
    removed = canon in ws_map
    ws_map.pop(canon, None)
    data["workspaces"] = ws_map
    saved = save_guard_policy(data, policy_path)
    return {"scope": "workspace", "workspace": canon, "removed": removed, "policy_path": str(saved)}
