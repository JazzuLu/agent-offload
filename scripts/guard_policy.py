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
import secrets
from dataclasses import dataclass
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
_DATE_SUFFIX_RE = re.compile(r"-(?:20\d{2}-?\d{2}-?\d{2}|20\d{6}|\d{4})$")
_GUI_EFFORT_SUFFIX_RE = re.compile(
    r"\s*\((low|medium|high|xhigh|extra\s+high|minimal)\)\s*$",
    re.IGNORECASE,
)
_EFFORT_TAGS: frozenset[str] = frozenset({"low", "medium", "high", "xhigh", "minimal"})
_HARD_FLAGSHIP_TOKENS: frozenset[str] = frozenset({
    "opus",
    "sonnet",
    "pro",
    "carbon",
    "neon",
    "fable",
    "astra",
})
_HARD_FLAGSHIP_RE = re.compile(
    r"(?:^|[-_./:\s])(opus|sonnet|pro|carbon|neon|fable|astra)(?:$|[-_./:\s0-9])",
    re.IGNORECASE,
)
_FLAGSHIP_MODEL_TOKEN_RE = _HARD_FLAGSHIP_RE
_FLAGSHIP_STEM_RE = re.compile(
    r"(?:^|[-_./:\s])((?:gpt|claude|grok)[-_.]?[456]|o[13])(?:$|[-_./:\s])",
    re.IGNORECASE,
)
_FLAGSHIP_STEM_SET: frozenset[str] = frozenset({
    "gpt-5",
    "gpt-6",
    "claude-4",
    "claude-5",
    "grok-4",
    "o1",
    "o3",
})
_CHEAP_VARIANT_TOKENS: frozenset[str] = frozenset({
    "mini",
    "nano",
    "flash",
    "flash_lite",
    "haiku",
    "lite",
    "micro",
    "small",
})
_CHEAP_VARIANT_TOKEN_RE = re.compile(
    r"(?:^|[-_./:\s])(?:mini|nano|flash|flash_lite|haiku|lite|micro|small)(?:$|[-_./:\s0-9])",
    re.IGNORECASE,
)
_CHEAP_SUBAGENT_TOKENS: frozenset[str] = frozenset({
    "flash",
    "flash_lite",
    "haiku",
    "fast",
    "mini",
    "nano",
    "spark",
    "helium",
    "hydrogen",
})
_CHEAP_SUBAGENT_TOKEN_RE = re.compile(
    r"(?:^|[-_./:\s])(?:flash|flash_lite|haiku|fast|mini|nano|spark|helium|hydrogen)(?:$|[-_./:\s0-9])",
    re.IGNORECASE,
)
_EXPLICIT_CHEAP_EXCEPTIONS: frozenset[str] = frozenset({"grok-4.7-build-fast"})
ALLOWED_SUBAGENT_MODELS: frozenset[str] = frozenset({
    "flash",
    "flash_lite",
    "haiku",
    "claude-haiku",
    "claude-3-5-haiku",
    "claude-haiku-4-5",
    "gemini-helium",
    "gemini-hydrogen",
})

_FAMILY_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?:^|[-_./:\s])(?:claude|opus|sonnet|haiku|fable)(?:$|[-_./:\s0-9])", re.IGNORECASE), "anthropic"),
    (re.compile(r"(?:^|[-_./:\s])(?:gpt|codex|astra)(?:$|[-_./:\s0-9])", re.IGNORECASE), "openai"),
    (re.compile(r"(?:^|[-_./:\s])o[134](?:$|[-_./:\s])", re.IGNORECASE), "openai"),
    (re.compile(r"(?:^|[-_./:\s])(?:gemini|gemma|helium|hydrogen|neon|carbon)(?:$|[-_./:\s0-9])", re.IGNORECASE), "google"),
    (re.compile(r"(?:^|[-_./:\s])grok(?:$|[-_./:\s0-9])", re.IGNORECASE), "xai"),
    (re.compile(r"(?:^|[-_./:\s])deepseek(?:$|[-_./:\s0-9])", re.IGNORECASE), "deepseek"),
    (re.compile(r"(?:^|[-_./:\s])(?:glm|zhipu)(?:$|[-_./:\s0-9])", re.IGNORECASE), "zhipu"),
    (re.compile(r"(?:^|[-_./:\s])qwen(?:$|[-_./:\s0-9])", re.IGNORECASE), "qwen"),
    (re.compile(r"(?:^|[-_./:\s])(?:kimi|moonshot)(?:$|[-_./:\s0-9])", re.IGNORECASE), "moonshot"),
    (re.compile(r"(?:^|[-_./:\s])minimax(?:$|[-_./:\s0-9])", re.IGNORECASE), "minimax"),
    (re.compile(r"(?:^|[-_./:\s])(?:step|stepfun)(?:$|[-_./:\s0-9])", re.IGNORECASE), "stepfun"),
    (re.compile(r"(?:^|[-_./:\s])llama(?:$|[-_./:\s0-9])", re.IGNORECASE), "meta"),
    (re.compile(r"(?:^|[-_./:\s])(?:mistral|devstral|codestral)(?:$|[-_./:\s0-9])", re.IGNORECASE), "mistral"),
)


@dataclass(frozen=True)
class ModelRef:
    raw: str
    provider_prefix: str
    leaf: str
    tags: tuple[str, ...]
    effort: str | None
    has_free_tag: bool
    canonical_base: str


def parse_model_ref(raw: str | None) -> ModelRef:
    """Parse a model ID or GUI display label into normalized structured components."""
    raw_str = str(raw or "").strip()
    if not raw_str:
        return ModelRef("", "", "", (), None, False, "")

    effort: str | None = None
    working = raw_str
    m_gui = _GUI_EFFORT_SUFFIX_RE.search(working)
    if m_gui:
        eff_raw = re.sub(r"\s+", " ", m_gui.group(1).strip().lower())
        effort = "xhigh" if eff_raw == "extra high" else eff_raw
        working = working[: m_gui.start()].strip()

    lowered = re.sub(r"\s+", "-", working.lower())
    if "/" in lowered:
        provider_prefix, leaf_part = lowered.rsplit("/", 1)
    else:
        provider_prefix, leaf_part = "", lowered

    tag_parts = leaf_part.split(":")
    leaf_no_tag = tag_parts[0]
    raw_tags = tuple(t.strip() for t in tag_parts[1:] if t.strip())
    for tag in raw_tags:
        if tag in _EFFORT_TAGS and effort is None:
            effort = tag
    has_free_tag = "free" in raw_tags
    leaf = leaf_no_tag.split("@", 1)[0]
    canonical_base = _DATE_SUFFIX_RE.sub("", leaf)
    return ModelRef(
        raw=raw_str,
        provider_prefix=provider_prefix,
        leaf=leaf,
        tags=raw_tags,
        effort=effort,
        has_free_tag=has_free_tag,
        canonical_base=canonical_base,
    )


def get_model_override(model: str | None, user_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return user `config.json` `model_overrides` dict matching raw, leaf, or canonical_base."""
    if not model or not isinstance(user_config, dict):
        return {}
    overrides = user_config.get("model_overrides")
    if not isinstance(overrides, dict):
        return {}
    ref = parse_model_ref(model)
    lowered_map = {str(k).strip().lower(): v for k, v in overrides.items() if isinstance(v, dict)}
    for cand in (ref.raw.lower(), f"{ref.provider_prefix}/{ref.leaf}" if ref.provider_prefix else ref.leaf, ref.leaf, ref.canonical_base):
        if cand and cand in lowered_map:
            return lowered_map[cand]
    return {}


def infer_model_family(
    model: str | None,
    backend: str = "",
    *,
    strict_verified: bool = False,
    catalog_family: str | None = None,
    user_config: dict[str, Any] | None = None,
    family_hint: str | list[str] | None = None,
) -> str:
    """Derive model family with strict token-anchored patterns.

    Security invariant: when ``strict_verified=True``, ``model_overrides.family``,
    ``family_hint``, opaque provider prefixes, and ``backend:*`` fallbacks are
    STRICTLY IGNORED so unverified aliases never falsely pass diversity checks.
    """
    ref = parse_model_ref(model)
    if not strict_verified:
        ov = get_model_override(model, user_config)
        ov_fam = str(ov.get("family") or "").strip().lower()
        if ov_fam not in ("", "unknown", "mixed"):
            return ov_fam
        if isinstance(family_hint, str):
            hint_fam = family_hint.strip().lower()
            if hint_fam not in ("", "unknown", "mixed"):
                return hint_fam
        elif isinstance(family_hint, list):
            clean = [
                str(h).strip().lower()
                for h in family_hint
                if str(h).strip().lower() not in ("", "unknown", "mixed")
            ]
            if len(clean) == 1:
                return clean[0]

    cat_fam = str(catalog_family or "").strip().lower()
    if cat_fam not in ("", "unknown", "mixed", "local"):
        return cat_fam

    for probe in (ref.leaf, ref.canonical_base):
        if not probe:
            continue
        for pat, family in _FAMILY_PATTERNS:
            if pat.search(probe):
                return family

    if strict_verified:
        return "unknown"

    if cat_fam == "local":
        return "local"

    raw_low = ref.raw.lower()
    if "/" in raw_low:
        prefix = raw_low.split("/", 1)[0].strip()
        if prefix:
            return prefix
    if backend:
        return f"backend:{backend.strip().lower()}"
    return "unknown"


def _normalize_stem(raw_stem: str) -> str:
    s = raw_stem.strip().lower()
    s = re.sub(r"[_.]", "-", s)
    if re.match(r"^(?:gpt|claude|grok)[456]$", s):
        s = s[:-1] + "-" + s[-1]
    return s


def flagship_match_reason(model: str | None) -> str:
    """Return non-empty reason if `model` is blocked by the unified 2-tier flagship gate."""
    raw = str(model or "").strip()
    if not raw:
        return "empty"
    if raw.lower() == "inherit":
        return "inherit"
    ref = parse_model_ref(raw)
    if not ref.leaf:
        return "empty"
    if ref.leaf in _EXPLICIT_CHEAP_EXCEPTIONS or ref.canonical_base in _EXPLICIT_CHEAP_EXCEPTIONS:
        return ""
    m_hard = _HARD_FLAGSHIP_RE.search(ref.leaf)
    if m_hard:
        return f"hard_flagship:{m_hard.group(1).lower()}"
    m_stem = _FLAGSHIP_STEM_RE.search(ref.leaf)
    if m_stem:
        norm_stem = _normalize_stem(m_stem.group(1))
        if norm_stem in _FLAGSHIP_STEM_SET and not _CHEAP_VARIANT_TOKEN_RE.search(ref.leaf):
            return f"flagship_stem:{norm_stem}"
    return ""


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


def is_flagship_model_token(model: str | None) -> bool:
    """Return True if `model` is empty, `inherit`, or blocked by the 2-tier flagship gate."""
    return bool(flagship_match_reason(model))


def is_cheap_subagent_model(
    model: str | None,
    *,
    extra_allowed: set[str] | frozenset[str] | None = None,
    allowed_models: set[str] | frozenset[str] | None = None,
) -> bool:
    """Return True only for explicit cheap subagent models (fail-closed on flagship/inherit)."""
    raw = str(model or "").strip()
    if not raw or raw.lower() == "inherit":
        return False
    if is_flagship_model_token(raw):
        return False
    ref = parse_model_ref(raw)
    if ref.leaf in _EXPLICIT_CHEAP_EXCEPTIONS or ref.canonical_base in _EXPLICIT_CHEAP_EXCEPTIONS:
        return True
    base_allowed = ALLOWED_SUBAGENT_MODELS if allowed_models is None else allowed_models
    candidates = {raw.lower(), ref.leaf, ref.canonical_base}
    if candidates & set(base_allowed):
        return True
    if extra_allowed and (candidates & {str(x).strip().lower() for x in extra_allowed}):
        return True
    return bool(_CHEAP_SUBAGENT_TOKEN_RE.search(ref.leaf))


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


def policy_lock_path(policy_path: str | pathlib.Path | None = None) -> pathlib.Path:
    """Canonical lock path for standalone guard_policy.json."""
    path = resolve_policy_path(policy_path)
    return path.with_name(f"{path.name}.lock")


def save_guard_policy(
    data: dict[str, Any],
    policy_path: str | pathlib.Path | None = None,
) -> pathlib.Path:
    """Atomically save standalone guard_policy.json with private permissions under lock."""
    path = resolve_policy_path(policy_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with platform_io.file_lock(policy_lock_path(path)):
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
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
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
    """Create or update an independent default or per-workspace guard policy (locked RMW)."""
    with platform_io.file_lock(policy_lock_path(policy_path)):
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
    """Reset default policy to balanced or remove a workspace guard policy entry (locked RMW)."""
    with platform_io.file_lock(policy_lock_path(policy_path)):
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
