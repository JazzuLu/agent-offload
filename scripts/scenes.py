#!/usr/bin/env python3
"""Zero-dependency Markdown scene loader for agent-offload.

Loads built-in scenes from `<plugin>/scenes/*.md`, user scenes from
`~/.config/agent-offload/scenes/*.md`, and (strictly opt-in via per-file
SHA-256 pinning) project scenes from `<cwd>/.agent-offload/scenes/*.md`.

Security invariant (v1.6 zero-trust):
- Untrusted repositories load ZERO scenes from `<cwd>/.agent-offload/scenes/`.
- Project scenes are loaded ONLY when `<cwd>` is pinned in user config
  `trusted_project_scenes` (dict mapping canonical repo path -> `{filename: sha256}`)
  AND the file resolves strictly inside `.agent-offload/scenes/` with a matching
  SHA-256 digest. Legacy path-only list entries are rejected to block
  `Trust -> git pull` scene injection.
"""

from __future__ import annotations

import hashlib
import pathlib
import re
from dataclasses import dataclass, replace
from typing import Any

import plugin_registry
from trust import normalize_trust

BUILTIN_SCENES_DIR = pathlib.Path(__file__).resolve().parent.parent / "scenes"
USER_SCENES_DIR = pathlib.Path.home() / ".config" / "agent-offload" / "scenes"

_ROUND2_SPLIT_RE = re.compile(r"(?im)^\s*===\s*ROUND\s*2\s*===\s*$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")


@dataclass(frozen=True)
class SceneSpec:
    name: str
    access: str  # "read" | "write"
    tier: str  # "worker" | "fast"
    default_thinking: str  # "low" | "medium" | "high"
    max_turns: int
    max_chars: int
    prompt: str
    after: str = ""
    max_rounds: int = 0
    preferred_backend: str | None = None
    source_path: str = ""
    trust: str = "read"
    source: str = "builtin"  # "builtin" | "user" | "project"
    trusted: bool = True
    round2_prompt: str = ""
    requires_tools: bool = False
    default_timeout: int | None = None
    role_id: str = ""
    role_family: str = ""
    review_compatible: bool = False
    preferred_role_pool: str = ""
    output_contract: str = ""

    def prompt_for_round(self, round_num: int = 1) -> str:
        """Return the Round-2 lightweight prompt when round_num >= 2 and defined."""
        if round_num >= 2 and self.round2_prompt:
            return self.round2_prompt
        return self.prompt


def resolve_scene_default_timeout(scene_spec: Any, defaults: dict[str, int]) -> int:
    """Resolve the enforced default timeout (seconds) for a SceneSpec."""
    explicit = getattr(scene_spec, "default_timeout", None)
    if explicit is not None:
        try:
            val = int(explicit)
            if val > 0:
                return val
        except (TypeError, ValueError):
            pass
    if getattr(scene_spec, "tier", None) == "fast":
        return defaults["fast"]
    access = getattr(scene_spec, "access", "read")
    return defaults.get(access, defaults["read"])


def _parse_bool(raw: str | None, *, default: bool) -> bool:
    if raw is None or not str(raw).strip():
        return default
    val = str(raw).strip().lower()
    if val in ("true", "yes", "1", "on"):
        return True
    if val in ("false", "no", "0", "off"):
        return False
    return default


def _parse_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    text = raw.lstrip("\ufeff")
    if not text.startswith("---\n") and not text.startswith("---\r\n"):
        return {}, text.strip()
    lines = text.splitlines()
    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx is None:
        return {}, text.strip()

    meta: dict[str, str] = {}
    for ln in lines[1:end_idx]:
        s = ln.strip()
        if not s or s.startswith("#") or ":" not in s:
            continue
        k, v = s.split(":", 1)
        meta[k.strip().lower()] = v.strip().strip('"').strip("'")

    body = "\n".join(lines[end_idx + 1 :]).strip()
    return meta, body


def _split_round2_body(body: str) -> tuple[str, str]:
    """Split scene body on `=== ROUND 2 ===` marker into (round1_prompt, round2_prompt)."""
    parts = _ROUND2_SPLIT_RE.split(body, maxsplit=1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return body.strip(), ""


def compute_scene_sha256(path: pathlib.Path) -> str:
    """Return lowercase SHA-256 hex digest of a scene file's raw bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest().lower()


def _is_contained_scene_file(
    path: pathlib.Path,
    scenes_root: pathlib.Path,
    repo_root: pathlib.Path | None = None,
) -> bool:
    """Return True iff `scenes_root` (when repo_root given) and `path` resolve inside bounds."""
    try:
        root_resolved = scenes_root.resolve()
        if repo_root is not None:
            root_resolved.relative_to(repo_root.resolve())
        file_resolved = path.resolve()
        if not file_resolved.is_file():
            return False
        file_resolved.relative_to(root_resolved)
        return True
    except (OSError, ValueError):
        return False


def _load_config_safe(config: dict[str, Any] | None = None) -> dict[str, Any]:
    if config is not None:
        return config if isinstance(config, dict) else {}
    try:
        import backends

        loaded = backends.load_user_config()
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def trusted_scene_hashes_for_cwd(
    cwd: str | pathlib.Path | None,
    config: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Return `{filename: sha256_hex}` pinned for `cwd`, or `{}` if untrusted.

    Strictly requires `trusted_project_scenes` to be a dict mapping canonical repo
    paths to `{filename: sha256_hex}`. Unhashed legacy list entries are rejected
    to close `Trust -> git pull` scene injection.
    """
    if not cwd:
        return {}
    try:
        target = pathlib.Path(cwd).expanduser().resolve()
    except OSError:
        return {}

    cfg = _load_config_safe(config)
    entries = cfg.get("trusted_project_scenes")
    if not isinstance(entries, dict):
        return {}

    for raw_repo, raw_hashes in entries.items():
        if not isinstance(raw_repo, str) or not raw_repo.strip() or not isinstance(raw_hashes, dict):
            continue
        try:
            if pathlib.Path(raw_repo.strip()).expanduser().resolve() != target:
                continue
        except OSError:
            continue
        valid: dict[str, str] = {}
        for fname, digest in raw_hashes.items():
            if (
                isinstance(fname, str)
                and fname.strip()
                and "/" not in fname
                and "\\" not in fname
                and isinstance(digest, str)
                and _SHA256_HEX_RE.fullmatch(digest.strip())
            ):
                valid[fname.strip()] = digest.strip().lower()
        return valid
    return {}


def is_trusted_project_cwd(
    cwd: str | pathlib.Path | None,
    config: dict[str, Any] | None = None,
) -> bool:
    """Return True iff `cwd` has at least one SHA-256-pinned project scene."""
    return bool(trusted_scene_hashes_for_cwd(cwd, config=config))


def list_project_scene_trust_status(
    cwd: str | pathlib.Path,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspect `<cwd>/.agent-offload/scenes/*.md` against SHA-256 pinned hashes."""
    repo_path = pathlib.Path(cwd).expanduser().resolve()
    proj_dir = repo_path / ".agent-offload" / "scenes"
    pinned = trusted_scene_hashes_for_cwd(repo_path, config=config)

    trusted_files: list[str] = []
    untrusted_or_modified: list[str] = []
    escaped_symlinks: list[str] = []
    present_names: set[str] = set()

    if proj_dir.exists() and proj_dir.is_dir():
        for p in sorted(proj_dir.glob("*.md")):
            present_names.add(p.name)
            if not _is_contained_scene_file(p, proj_dir, repo_root=repo_path):
                escaped_symlinks.append(p.name)
                continue
            try:
                digest = compute_scene_sha256(p)
            except OSError:
                untrusted_or_modified.append(p.name)
                continue
            if pinned.get(p.name) == digest:
                trusted_files.append(p.name)
            else:
                untrusted_or_modified.append(p.name)

    missing_pinned = sorted(name for name in pinned if name not in present_names)
    return {
        "repo": str(repo_path),
        "scenes_dir": str(proj_dir),
        "trusted_files": trusted_files,
        "untrusted_or_modified": untrusted_or_modified,
        "missing_pinned": missing_pinned,
        "escaped_symlinks": escaped_symlinks,
    }


def trust_project_repo(cwd: str | pathlib.Path) -> dict[str, Any]:
    """Pin SHA-256 hashes for all valid `.agent-offload/scenes/*.md` files in `cwd`."""
    import backends

    repo_path = pathlib.Path(cwd).expanduser().resolve()
    if not repo_path.is_dir():
        raise ValueError(f"Repository directory does not exist: {repo_path}")
    proj_dir = repo_path / ".agent-offload" / "scenes"

    pinned: dict[str, str] = {}
    skipped_symlinks: list[str] = []
    if proj_dir.exists() and proj_dir.is_dir():
        for p in sorted(proj_dir.glob("*.md")):
            if not _is_contained_scene_file(p, proj_dir, repo_root=repo_path):
                skipped_symlinks.append(p.name)
                continue
            pinned[p.name] = compute_scene_sha256(p)

    cfg = backends.load_user_config()
    raw_map = cfg.get("trusted_project_scenes")
    trust_map: dict[str, dict[str, str]] = {}
    if isinstance(raw_map, dict):
        for k, v in raw_map.items():
            if isinstance(k, str) and isinstance(v, dict):
                try:
                    canon_k = str(pathlib.Path(k).expanduser().resolve())
                except OSError:
                    canon_k = k
                if canon_k != str(repo_path):
                    trust_map[canon_k] = v

    if pinned:
        trust_map[str(repo_path)] = pinned
    cfg["trusted_project_scenes"] = trust_map
    cfg_path = backends.save_user_config(cfg)
    return {
        "repo": str(repo_path),
        "pinned": pinned,
        "skipped_symlinks": skipped_symlinks,
        "config_path": str(cfg_path),
    }


def untrust_project_repo(cwd: str | pathlib.Path) -> dict[str, Any]:
    """Revoke SHA-256 project scene trust for `cwd`."""
    import backends

    repo_path = pathlib.Path(cwd).expanduser().resolve()
    cfg = backends.load_user_config()
    raw_map = cfg.get("trusted_project_scenes")
    removed = False
    new_map: dict[str, dict[str, str]] = {}
    if isinstance(raw_map, dict):
        for k, v in raw_map.items():
            if not isinstance(k, str) or not isinstance(v, dict):
                continue
            try:
                canon_k = str(pathlib.Path(k).expanduser().resolve())
            except OSError:
                canon_k = k
            if canon_k == str(repo_path):
                removed = True
                continue
            new_map[canon_k] = v
    cfg["trusted_project_scenes"] = new_map
    cfg_path = backends.save_user_config(cfg)
    return {
        "repo": str(repo_path),
        "removed": removed,
        "config_path": str(cfg_path),
    }


def _load_scene_file(
    path: pathlib.Path,
    *,
    source: str = "builtin",
    trusted: bool = True,
) -> SceneSpec:
    raw = path.read_text(encoding="utf-8")
    meta, body = _parse_frontmatter(raw)
    round1_prompt, round2_prompt = _split_round2_body(body)
    name = (meta.get("name") or path.stem).strip().lower()
    access = (meta.get("access") or ("write" if name == "exec" else "read")).strip().lower()
    if access not in ("read", "write"):
        access = "read"
    tier = (meta.get("tier") or ("fast" if name == "fast" else "worker")).strip().lower()
    if tier not in ("worker", "fast"):
        tier = "worker"
    default_thinking = (meta.get("default_thinking") or ("low" if tier == "fast" else "high")).strip().lower()
    try:
        max_turns = int(meta.get("max_turns") or (16 if access == "write" else 10))
    except ValueError:
        max_turns = 10
    try:
        max_chars = int(meta.get("max_chars") or (3000 if tier == "fast" else 5000))
    except ValueError:
        max_chars = 5000
    try:
        max_rounds = int(meta.get("max_rounds") or 0)
    except ValueError:
        max_rounds = 0
    pref = (meta.get("prefer") or meta.get("preferred_backend") or "").strip().lower() or None
    after = (meta.get("after") or "").strip() if trusted else ""
    raw_trust = meta.get("trust") if meta.get("trust") is not None else meta.get("trust_tier")
    trust_tier = normalize_trust(raw_trust, access=access)
    requires_tools = _parse_bool(meta.get("requires_tools"), default=(tier != "fast"))
    default_timeout: int | None = None
    raw_to = (meta.get("default_timeout") or meta.get("timeout") or "").strip()
    if raw_to:
        try:
            parsed_to = int(raw_to)
            if parsed_to > 0:
                default_timeout = parsed_to
        except ValueError:
            default_timeout = None
    role_id = (meta.get("id") or meta.get("role_id") or "").strip()
    role_family = (meta.get("role_family") or "").strip().lower()
    review_compatible = _parse_bool(
        meta.get("review_compatible"),
        default=(role_family == "reviewer" or name in ("review-diff", "check-plan", "ux-ui-review")),
    )
    preferred_role_pool = (meta.get("preferred_role_pool") or "").strip().lower()
    output_contract = (meta.get("output_contract") or "").strip()
    return SceneSpec(
        name=name,
        access=access,
        tier=tier,
        default_thinking=default_thinking,
        max_turns=max_turns,
        max_chars=max_chars,
        prompt=round1_prompt,
        after=after,
        max_rounds=max_rounds,
        preferred_backend=pref,
        source_path=str(path),
        trust=trust_tier,
        source=source,
        trusted=trusted,
        round2_prompt=round2_prompt,
        requires_tools=requires_tools,
        default_timeout=default_timeout,
        role_id=role_id,
        role_family=role_family,
        review_compatible=review_compatible,
        preferred_role_pool=preferred_role_pool,
        output_contract=output_contract,
    )


def load_all_scenes(cwd: str | None = None) -> dict[str, SceneSpec]:
    """Load scenes safely with strict zero-trust default-deny for project scenes.

    Built-in and user scenes always load. Project scenes under
    `<cwd>/.agent-offload/scenes/*.md` load ONLY when `<cwd>` has explicit
    per-file SHA-256 hashes pinned in `trusted_project_scenes`, the file
    resolves strictly inside `.agent-offload/scenes/`, and its current SHA-256
    matches the pinned hash. Untrusted repos load zero project scenes.
    """
    registry: dict[str, SceneSpec] = {}
    for source, d in (("builtin", BUILTIN_SCENES_DIR), ("user", USER_SCENES_DIR)):
        if not d.exists() or not d.is_dir():
            continue
        for p in sorted(d.glob("*.md")):
            try:
                spec = _load_scene_file(p, source=source, trusted=True)
                registry[spec.name] = spec
            except Exception:
                continue

    if cwd:
        repo_path = pathlib.Path(cwd).expanduser().resolve()
        proj_dir = repo_path / ".agent-offload" / "scenes"
        if proj_dir.exists() and proj_dir.is_dir():
            pinned_hashes = trusted_scene_hashes_for_cwd(cwd)
            if pinned_hashes:
                for p in sorted(proj_dir.glob("*.md")):
                    if not _is_contained_scene_file(p, proj_dir, repo_root=repo_path):
                        continue
                    expected = pinned_hashes.get(p.name)
                    if not expected:
                        continue
                    try:
                        if compute_scene_sha256(p) != expected:
                            continue
                        spec = _load_scene_file(p, source="project", trusted=True)
                        registry[spec.name] = spec
                    except Exception:
                        continue
    return registry


def get_scene(
    name: str,
    cwd: str | None = None,
    *,
    config_dir: str | pathlib.Path | None = None,
) -> SceneSpec:
    scenes = load_all_scenes(cwd)
    key = (name or "research").strip().lower()
    role_info = plugin_registry.resolve_role_slug(key, config_dir=config_dir)
    if key in scenes:
        spec = scenes[key]
    elif role_info["slug"] in scenes:
        spec = scenes[role_info["slug"]]
    else:
        avail = ", ".join(sorted(scenes.keys()))
        raise ValueError(f"Unknown scene {name!r}. Available scenes: {avail}")

    plugin_id = role_info.get("plugin_id")
    if spec.source == "builtin" and plugin_id and not role_info.get("enabled", True):
        raise ValueError(
            f"[CONFIG_ERROR] Built-in role '{plugin_id}' is disabled. "
            f"Re-enable with `offload.py plugin on {plugin_id}`."
        )
    if not spec.role_id and plugin_id:
        spec = replace(spec, role_id=str(plugin_id))
    return spec


def list_scenes_summary(cwd: str | None = None) -> list[dict[str, Any]]:
    scenes = load_all_scenes(cwd)
    return [
        {
            "name": s.name,
            "access": s.access,
            "trust": s.trust,
            "requires_tools": s.requires_tools,
            "has_round2": bool(s.round2_prompt),
            "tier": s.tier,
            "default_thinking": s.default_thinking,
            "max_turns": s.max_turns,
            "max_rounds": s.max_rounds,
            "after": s.after,
            "description": getattr(s, "description", "") or "",
            "source_path": s.source_path,
            "source": s.source,
            "trusted": s.trusted,
        }
        for s in scenes.values()
    ]
