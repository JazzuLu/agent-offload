#!/usr/bin/env python3
"""Zero-dependency Markdown scene loader for agent-offload.

Loads built-in scenes from `<plugin>/scenes/*.md` plus optional user/project
overrides from:
1. `<cwd>/.agent-offload/scenes/*.md` (highest priority)
2. `~/.config/agent-offload/scenes/*.md`
3. `<plugin>/scenes/*.md` (built-in defaults)
"""

from __future__ import annotations

import pathlib
from dataclasses import dataclass
from typing import Any

from trust import normalize_trust

BUILTIN_SCENES_DIR = pathlib.Path(__file__).resolve().parent.parent / "scenes"
USER_SCENES_DIR = pathlib.Path.home() / ".config" / "agent-offload" / "scenes"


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


def is_trusted_project_cwd(
    cwd: str | pathlib.Path | None,
    config: dict[str, Any] | None = None,
) -> bool:
    """Return True iff `cwd` is explicitly allowlisted in `trusted_project_scenes`."""
    if not cwd:
        return False
    try:
        target = pathlib.Path(cwd).expanduser().resolve()
    except OSError:
        return False
    if config is None:
        try:
            import backends

            config = backends.load_user_config()
        except Exception:
            config = {}
    entries = config.get("trusted_project_scenes") if isinstance(config, dict) else None
    if not isinstance(entries, list):
        return False
    for raw in entries:
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            if pathlib.Path(raw.strip()).expanduser().resolve() == target:
                return True
        except OSError:
            continue
    return False


def _load_scene_file(
    path: pathlib.Path,
    *,
    source: str = "builtin",
    trusted: bool = True,
) -> SceneSpec:
    raw = path.read_text(encoding="utf-8")
    meta, body = _parse_frontmatter(raw)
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
    trust_tier = normalize_trust(meta.get("trust"), access=access)
    return SceneSpec(
        name=name,
        access=access,
        tier=tier,
        default_thinking=default_thinking,
        max_turns=max_turns,
        max_chars=max_chars,
        prompt=body,
        after=after,
        max_rounds=max_rounds,
        preferred_backend=pref,
        source_path=str(path),
        trust=trust_tier,
        source=source,
        trusted=trusted,
    )


def _scene_dirs(cwd: str | None = None) -> list[pathlib.Path]:
    dirs: list[pathlib.Path] = [BUILTIN_SCENES_DIR, USER_SCENES_DIR]
    if cwd:
        dirs.append(pathlib.Path(cwd) / ".agent-offload" / "scenes")
    return dirs


def load_all_scenes(cwd: str | None = None) -> dict[str, SceneSpec]:
    """Load scenes safely: built-in & user scenes cannot be shadowed by untrusted repos.

    Untrusted project scenes (`.agent-offload/scenes/*.md` when `cwd` is not in
    `trusted_project_scenes`) may define new custom scene names, but:
    - cannot override built-in or user-defined scene names;
    - have their Brain-facing `after` directives stripped (`trusted=False`).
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
        proj_dir = pathlib.Path(cwd) / ".agent-offload" / "scenes"
        if proj_dir.exists() and proj_dir.is_dir():
            project_trusted = is_trusted_project_cwd(cwd)
            protected_names = set(registry.keys())
            for p in sorted(proj_dir.glob("*.md")):
                try:
                    spec = _load_scene_file(p, source="project", trusted=project_trusted)
                    if not project_trusted and spec.name in protected_names:
                        continue
                    registry[spec.name] = spec
                except Exception:
                    continue
    return registry


def get_scene(name: str, cwd: str | None = None) -> SceneSpec:
    scenes = load_all_scenes(cwd)
    key = (name or "research").strip().lower()
    if key not in scenes:
        avail = ", ".join(sorted(scenes.keys()))
        raise ValueError(f"Unknown scene {name!r}. Available scenes: {avail}")
    return scenes[key]


def list_scenes_summary(cwd: str | None = None) -> list[dict[str, Any]]:
    scenes = load_all_scenes(cwd)
    return [
        {
            "name": s.name,
            "access": s.access,
            "trust": s.trust,
            "tier": s.tier,
            "default_thinking": s.default_thinking,
            "max_turns": s.max_turns,
            "max_rounds": s.max_rounds,
            "after": s.after,
            "source_path": s.source_path,
            "source": s.source,
            "trusted": s.trusted,
        }
        for s in scenes.values()
    ]
