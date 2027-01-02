#!/usr/bin/env python3
"""Synchronize official plugin entries from ``agent-offload-plugins`` releases.

Downloads ``pins.json`` and every official plugin tarball from a pinned
``JazzuLu/agent-offload-plugins`` GitHub Release, independently recomputes both
``archive_sha256`` and canonical ``tree_sha256`` (via ``plugin_registry``),
validates the extracted ``ao-plugin.json`` manifest, and updates
``registry/plugins/official/<slug>.json`` while preserving curated registry
fields (``ratings``, ``tags``, ``links``, ``yanked_versions``, and
``status="yanked_security"``).

Hybrid auto-merge gate:
  Sets ``safe_auto_merge: false`` in the emitted report whenever a sync:
  - introduces a brand-new plugin ID,
  - expands permissions (``plugin_registry.detect_privilege_escalation``),
  - changes trust/transport surface (``trust_tier``, ``transport.type``,
    ``trust.integration_mode``, ``trust.writes_workspace``),
  - marks ``breaking: true``, declares ``auth_migration``, or jumps major SemVer,
  - touches a plugin with ``status == "yanked_security"``.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import pathlib
import re
import sys
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_registry as br  # noqa: E402
import platform_io  # noqa: E402
import plugin_registry as pr  # noqa: E402

REPO_ROOT = SCRIPTS_DIR.parent
DEFAULT_SOURCE_REPO = "JazzuLu/agent-offload-plugins"
DEFAULT_RELEASE_BASE = f"https://github.com/{DEFAULT_SOURCE_REPO}/releases/download"
DEFAULT_LATEST_API = f"https://api.github.com/repos/{DEFAULT_SOURCE_REPO}/releases/latest"

_TAG_RE = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?$")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_ARCHIVE_RE = re.compile(r"^ao-plugin-[a-z0-9][a-z0-9-]*-[0-9A-Za-z._-]+\.tar\.gz$")
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

MAX_PINS_BYTES = 2 * 1024 * 1024
MAX_ARCHIVE_BYTES = 25 * 1024 * 1024
MAX_MEMBER_BYTES = 10 * 1024 * 1024
MAX_MEMBER_COUNT = 512
HTTP_TIMEOUT_S = 30.0

_SYNCED_MANIFEST_FIELDS = (
    "version",
    "license",
    "kind",
    "subtype",
    "name",
    "summary",
    "provides",
    "capabilities",
    "compatibility",
    "trust_tier",
    "billing_hint",
    "trust",
    "transport",
)

_OPTIONAL_MANIFEST_FIELDS = (
    "breaking",
    "breaking_notes",
    "auth_migration",
    "release_notes_url",
    "default_install",
    "removable",
)


class SyncError(Exception):
    """Raised when official plugin sync fails any integrity or schema check."""


def _ensure_utf8_stdio() -> None:
    """Force UTF-8 stdout/stderr on Windows so bilingual plugin names never crash."""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _is_loopback_http(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1")


def _http_get_bytes(url: str, *, max_bytes: int, accept: str | None = None) -> bytes:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" and not _is_loopback_http(url):
        raise SyncError(f"Refusing non-HTTPS URL: {url!r}")
    headers = {"User-Agent": "agent-offload-sync/1.0"}
    if accept:
        headers["Accept"] = accept
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token and parsed.hostname in ("api.github.com", "github.com"):
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
            data = resp.read(max_bytes + 1)
    except urllib.error.URLError as exc:
        raise SyncError(f"Failed to fetch {url}: {exc}") from exc
    if len(data) > max_bytes:
        raise SyncError(f"Response from {url} exceeds max size ({max_bytes} bytes)")
    return data


def resolve_latest_release_tag(api_url: str = DEFAULT_LATEST_API) -> str:
    raw = _http_get_bytes(api_url, max_bytes=MAX_PINS_BYTES, accept="application/vnd.github+json")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SyncError(f"Invalid GitHub latest-release JSON: {exc}") from exc
    tag = payload.get("tag_name") if isinstance(payload, dict) else None
    if not isinstance(tag, str) or not _TAG_RE.match(tag):
        raise SyncError(f"Invalid latest release tag_name: {tag!r}")
    return tag


def _safe_extract_tarball_bytes(data: bytes, dest_dir: pathlib.Path) -> pathlib.Path:
    """Safely extract a gzipped tarball into dest_dir and return the plugin root dir."""
    dest_resolved = dest_dir.resolve()
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
            members = tf.getmembers()
            if not members:
                raise SyncError("Archive is empty")
            if len(members) > MAX_MEMBER_COUNT:
                raise SyncError(f"Archive has too many members ({len(members)} > {MAX_MEMBER_COUNT})")
            total_unpacked = 0
            seen_lower: set[str] = set()
            for member in members:
                if member.issym() or member.islnk():
                    raise SyncError(f"Archive contains forbidden symlink/hardlink: {member.name!r}")
                if not (member.isdir() or member.isfile()):
                    raise SyncError(f"Archive contains forbidden special file: {member.name!r}")
                if member.size < 0 or member.size > MAX_MEMBER_BYTES:
                    raise SyncError(f"Archive member size out of bounds: {member.name!r} ({member.size})")
                total_unpacked += member.size
                if total_unpacked > MAX_ARCHIVE_BYTES:
                    raise SyncError("Archive unpacked size exceeds limit")
                rel = pathlib.PurePosixPath(member.name)
                if rel.is_absolute() or ".." in rel.parts:
                    raise SyncError(f"Archive contains path traversal: {member.name!r}")
                norm_lower = rel.as_posix().rstrip("/").lower()
                if norm_lower and norm_lower in seen_lower:
                    raise SyncError(f"Archive contains case-colliding path: {member.name!r}")
                if norm_lower:
                    seen_lower.add(norm_lower)
                target = (dest_resolved / pathlib.Path(*rel.parts)).resolve()
                try:
                    target.relative_to(dest_resolved)
                except ValueError as exc:
                    raise SyncError(f"Archive escapes target directory: {member.name!r}") from exc
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    src = tf.extractfile(member)
                    if src is None:
                        raise SyncError(f"Unable to read archive member: {member.name!r}")
                    with src, open(target, "wb") as out:
                        out.write(src.read())
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise SyncError(f"Invalid tarball archive: {exc}") from exc

    if (dest_resolved / "ao-plugin.json").is_file():
        return dest_resolved
    top_entries = [p for p in dest_resolved.iterdir() if p.name != "__MACOSX"]
    if len(top_entries) == 1 and top_entries[0].is_dir() and (top_entries[0] / "ao-plugin.json").is_file():
        return top_entries[0]
    raise SyncError("Extracted archive does not contain a valid top-level ao-plugin.json")


def _validate_pins_payload(payload: Any) -> tuple[str, list[dict[str, Any]]]:
    if not isinstance(payload, dict):
        raise SyncError("pins.json must be a JSON object")
    if payload.get("schema_version") != 1:
        raise SyncError(f"Unsupported pins.json schema_version: {payload.get('schema_version')!r}")
    commit_sha = payload.get("commit_sha")
    if not isinstance(commit_sha, str) or not _SHA40_RE.match(commit_sha):
        raise SyncError(f"pins.json commit_sha must be 40-char lowercase hex, got {commit_sha!r}")
    plugins = payload.get("plugins")
    if not isinstance(plugins, list) or not plugins:
        raise SyncError("pins.json must contain a non-empty plugins list")
    validated: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in plugins:
        if not isinstance(item, dict):
            raise SyncError("pins.json plugin entry must be an object")
        pid = item.get("id")
        slug = item.get("slug")
        version = item.get("version")
        subdir = item.get("subdir")
        archive = item.get("archive")
        tree_sha = item.get("tree_sha256")
        archive_sha = item.get("archive_sha256")
        if not isinstance(pid, str) or not pid.startswith("official/") or not pr.validate_plugin_id(pid):
            raise SyncError(f"Invalid official plugin id in pins.json: {pid!r}")
        if pid in seen_ids:
            raise SyncError(f"Duplicate plugin id in pins.json: {pid!r}")
        seen_ids.add(pid)
        if not isinstance(slug, str) or not _SLUG_RE.match(slug) or pid != f"official/{slug}":
            raise SyncError(f"Plugin slug/id mismatch in pins.json: id={pid!r}, slug={slug!r}")
        if not isinstance(version, str) or not version.strip():
            raise SyncError(f"Missing version for {pid}")
        if not isinstance(subdir, str) or not subdir.startswith("plugins/"):
            raise SyncError(f"Invalid subdir for {pid}: {subdir!r}")
        if not isinstance(archive, str) or not _ARCHIVE_RE.match(archive):
            raise SyncError(f"Invalid archive filename for {pid}: {archive!r}")
        if not isinstance(tree_sha, str) or not _SHA256_RE.match(tree_sha):
            raise SyncError(f"Invalid tree_sha256 for {pid}: {tree_sha!r}")
        if not isinstance(archive_sha, str) or not _SHA256_RE.match(archive_sha):
            raise SyncError(f"Invalid archive_sha256 for {pid}: {archive_sha!r}")
        validated.append(item)
    return commit_sha, validated


def _build_new_entry_skeleton(
    *,
    pid: str,
    slug: str,
    subdir: str,
    source_repo: str,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "api_version": "2.0",
        "id": pid,
        "origin": "official",
        "verification": "official",
        "status": "preview",
        "source_repo": source_repo,
        "source_subdir": subdir,
        "ratings": json.loads(json.dumps(br.DEFAULT_RATINGS_SLOT)),
        "tags": [slug],
        "links": {
            "homepage": f"https://github.com/{source_repo}/tree/main/{subdir}",
            "docs": f"https://agentoffload.dev/plugins/official-{slug}/",
        },
    }


def _merge_official_entry(
    *,
    existing: dict[str, Any] | None,
    manifest: dict[str, Any],
    pin: dict[str, Any],
    commit_sha: str,
    download_url: str,
    release_notes_url: str,
    source_repo: str,
) -> dict[str, Any]:
    pid = pin["id"]
    slug = pin["slug"]
    subdir = pin["subdir"]
    merged = (
        json.loads(json.dumps(existing))
        if isinstance(existing, dict)
        else _build_new_entry_skeleton(pid=pid, slug=slug, subdir=subdir, source_repo=source_repo)
    )

    merged["schema_version"] = 1
    merged["api_version"] = manifest.get("api_version", "2.0")
    merged["id"] = pid
    merged["origin"] = "official"
    merged["verification"] = "official"
    merged["source_repo"] = source_repo
    merged["source_subdir"] = subdir
    merged["commit_sha"] = commit_sha
    merged["tree_sha256"] = pin["tree_sha256"]
    merged["archive_sha256"] = pin["archive_sha256"]
    merged["download_url"] = download_url

    # Preserve yanked_security status unconditionally (never downgrade a security yank)
    if existing is not None and existing.get("status") == "yanked_security":
        merged["status"] = "yanked_security"
    elif "status" not in merged or not merged["status"]:
        merged["status"] = "preview"

    for key in _SYNCED_MANIFEST_FIELDS:
        if key in manifest:
            merged[key] = json.loads(json.dumps(manifest[key]))

    for key in _OPTIONAL_MANIFEST_FIELDS:
        if key in manifest and manifest[key] is not None:
            merged[key] = json.loads(json.dumps(manifest[key]))
        else:
            merged.pop(key, None)

    if "release_notes_url" not in merged:
        merged["release_notes_url"] = release_notes_url

    return merged


def _manifest_to_lock_shape(entry: dict[str, Any]) -> dict[str, Any]:
    trust = entry.get("trust") if isinstance(entry.get("trust"), dict) else {}
    transport = entry.get("transport") if isinstance(entry.get("transport"), dict) else {}
    return {
        "trust_tier": entry.get("trust_tier", "read"),
        "transport_type": transport.get("type", ""),
        "writes_workspace": bool(trust.get("writes_workspace", False)),
        "permissions": pr._extract_permissions(entry),
    }


def _classify_plugin_risk(
    *,
    pid: str,
    existing: dict[str, Any] | None,
    updated: dict[str, Any],
) -> list[str]:
    reasons: list[str] = []
    if existing is None:
        reasons.append(f"new_plugin:{pid}")
        return reasons

    if existing.get("status") == "yanked_security":
        reasons.append(f"yanked_security:{pid}")

    old_ver = str(existing.get("version") or "")
    new_ver = str(updated.get("version") or "")
    if pr._parse_stable_semver(new_ver) is None:
        reasons.append(f"prerelease_or_non_semver:{pid}:{new_ver}")
    if pr._is_major_semver_jump(old_ver, new_ver):
        reasons.append(f"major_semver_jump:{pid}:{old_ver}->{new_ver}")

    if updated.get("breaking") is True:
        reasons.append(f"breaking_flag:{pid}")
    if isinstance(updated.get("auth_migration"), dict):
        reasons.append(f"auth_migration:{pid}")

    esc = pr.detect_privilege_escalation(_manifest_to_lock_shape(existing), updated)
    for r in esc:
        reasons.append(f"privilege_escalation:{pid}:{r}")

    if existing.get("trust_tier") != updated.get("trust_tier"):
        reasons.append(f"trust_tier_changed:{pid}:{existing.get('trust_tier')}->{updated.get('trust_tier')}")

    old_t = existing.get("transport") if isinstance(existing.get("transport"), dict) else {}
    new_t = updated.get("transport") if isinstance(updated.get("transport"), dict) else {}
    if old_t.get("type") != new_t.get("type"):
        reasons.append(f"transport_changed:{pid}:{old_t.get('type')}->{new_t.get('type')}")

    old_trust = existing.get("trust") if isinstance(existing.get("trust"), dict) else {}
    new_trust = updated.get("trust") if isinstance(updated.get("trust"), dict) else {}
    if old_trust.get("integration_mode") != new_trust.get("integration_mode"):
        reasons.append(
            f"integration_mode_changed:{pid}:{old_trust.get('integration_mode')}->{new_trust.get('integration_mode')}"
        )

    return reasons


def sync_official_plugins(
    *,
    tag: str,
    root: pathlib.Path = REPO_ROOT,
    pins_url: str | None = None,
    tarball_base_url: str | None = None,
    source_repo: str = DEFAULT_SOURCE_REPO,
    dry_run: bool = False,
    allow_downgrade: bool = False,
) -> dict[str, Any]:
    if not _TAG_RE.match(tag):
        raise SyncError(f"Invalid release tag: {tag!r}")

    expected_release_base = f"https://github.com/{source_repo}/releases/download/{tag}"
    if pins_url is None:
        resolved_pins_url = f"{expected_release_base}/pins.json"
        resolved_tarball_base = expected_release_base
        canonical_download_base = expected_release_base
    else:
        if _is_loopback_http(pins_url):
            resolved_pins_url = pins_url
            resolved_tarball_base = (tarball_base_url or pins_url.rsplit("/", 1)[0]).rstrip("/")
            if not _is_loopback_http(resolved_tarball_base):
                raise SyncError("Loopback pins_url requires loopback tarball_base_url")
            canonical_download_base = expected_release_base
        else:
            expected_pins = f"{expected_release_base}/pins.json"
            if pins_url != expected_pins:
                raise SyncError(f"Production pins_url must exactly match {expected_pins!r}, got {pins_url!r}")
            if tarball_base_url and tarball_base_url.rstrip("/") != expected_release_base:
                raise SyncError(
                    f"Production tarball_base_url must exactly match {expected_release_base!r}"
                )
            resolved_pins_url = expected_pins
            resolved_tarball_base = expected_release_base
            canonical_download_base = expected_release_base

    pins_bytes = _http_get_bytes(resolved_pins_url, max_bytes=MAX_PINS_BYTES)
    try:
        pins_payload = json.loads(pins_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SyncError(f"Invalid pins.json content: {exc}") from exc

    commit_sha, pins = _validate_pins_payload(pins_payload)
    official_dir = root / "registry" / "plugins" / "official"
    official_dir.mkdir(parents=True, exist_ok=True)
    release_notes_url = f"https://github.com/{source_repo}/releases/tag/{tag}"

    changed_plugins: list[dict[str, Any]] = []
    unchanged_plugins: list[str] = []
    review_reasons: list[str] = []
    pending_writes: list[tuple[pathlib.Path, str]] = []

    for pin in pins:
        pid = pin["id"]
        slug = pin["slug"]
        archive = pin["archive"]
        fetch_url = f"{resolved_tarball_base}/{archive}"
        canonical_download_url = f"{canonical_download_base}/{archive}"
        if not canonical_download_url.startswith(expected_release_base + "/"):
            raise SyncError(f"Canonical download_url outside pinned release base: {canonical_download_url!r}")

        archive_bytes = _http_get_bytes(fetch_url, max_bytes=MAX_ARCHIVE_BYTES)
        actual_archive_sha = hashlib.sha256(archive_bytes).hexdigest()
        if actual_archive_sha != pin["archive_sha256"]:
            raise SyncError(
                f"{pid}: archive_sha256 mismatch (pins={pin['archive_sha256']}, actual={actual_archive_sha})"
            )

        with tempfile.TemporaryDirectory(prefix=f"ao-sync-{slug}-") as tmpdir:
            plugin_dir = _safe_extract_tarball_bytes(archive_bytes, pathlib.Path(tmpdir))
            actual_tree_sha = pr.compute_tree_sha256(plugin_dir)
            if actual_tree_sha != pin["tree_sha256"]:
                raise SyncError(
                    f"{pid}: tree_sha256 mismatch (pins={pin['tree_sha256']}, actual={actual_tree_sha})"
                )
            manifest_path = plugin_dir / "ao-plugin.json"
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise SyncError(f"{pid}: invalid ao-plugin.json in archive ({exc})") from exc

        if not isinstance(manifest, dict):
            raise SyncError(f"{pid}: ao-plugin.json must be a JSON object")
        if manifest.get("id") != pid:
            raise SyncError(f"{pid}: archive ao-plugin.json id mismatch ({manifest.get('id')!r})")
        if manifest.get("version") != pin["version"]:
            raise SyncError(
                f"{pid}: archive ao-plugin.json version mismatch "
                f"(pins={pin['version']!r}, manifest={manifest.get('version')!r})"
            )

        target_path = official_dir / f"{slug}.json"
        existing: dict[str, Any] | None = None
        if target_path.is_file():
            try:
                existing = json.loads(target_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise SyncError(f"{target_path}: invalid existing registry JSON ({exc})") from exc

        if existing is not None and not allow_downgrade:
            old_sv = pr._parse_stable_semver(str(existing.get("version") or ""))
            new_sv = pr._parse_stable_semver(str(pin["version"]))
            if old_sv is not None and new_sv is None:
                raise SyncError(
                    f"{pid}: refusing prerelease/non-SemVer replacement of stable version "
                    f"({existing.get('version')} -> {pin['version']})"
                )
            if old_sv is not None and new_sv is not None and new_sv < old_sv:
                raise SyncError(
                    f"{pid}: refusing SemVer downgrade ({existing.get('version')} -> {pin['version']})"
                )

        if (
            existing is not None
            and existing.get("version") == pin["version"]
            and existing.get("tree_sha256") == pin["tree_sha256"]
            and existing.get("archive_sha256") == pin["archive_sha256"]
        ):
            unchanged_plugins.append(pid)
            continue

        updated = _merge_official_entry(
            existing=existing,
            manifest=manifest,
            pin=pin,
            commit_sha=commit_sha,
            download_url=canonical_download_url,
            release_notes_url=release_notes_url,
            source_repo=source_repo,
        )

        val_errors = br.validate_registry_entry(
            updated,
            expected_dir_origin="official",
            rel_label=f"registry/plugins/official/{slug}.json",
        )
        if val_errors:
            raise SyncError("Synced entry failed registry validation:\n- " + "\n- ".join(val_errors))

        rendered = json.dumps(updated, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        existing_rendered = (
            json.dumps(existing, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
            if existing is not None
            else None
        )
        if rendered == existing_rendered:
            unchanged_plugins.append(pid)
            continue

        reasons = _classify_plugin_risk(pid=pid, existing=existing, updated=updated)
        review_reasons.extend(reasons)
        changed_plugins.append(
            {
                "id": pid,
                "from_version": existing.get("version") if existing else None,
                "to_version": updated["version"],
                "tree_sha256": updated["tree_sha256"],
                "archive_sha256": updated["archive_sha256"],
                "review_reasons": reasons,
            }
        )
        pending_writes.append((target_path, rendered))

    if not dry_run:
        for target_path, rendered in pending_writes:
            tmp_path = target_path.with_suffix(".json.tmp")
            try:
                tmp_path.write_text(rendered, encoding="utf-8", newline="\n")
                platform_io.atomic_replace(tmp_path, target_path)
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

    has_changes = bool(changed_plugins)
    safe_auto_merge = has_changes and not review_reasons
    return {
        "ok": True,
        "tag": tag,
        "commit_sha": commit_sha,
        "dry_run": dry_run,
        "has_changes": has_changes,
        "safe_auto_merge": safe_auto_merge,
        "changed_plugins": changed_plugins,
        "unchanged_plugins": unchanged_plugins,
        "review_reasons": review_reasons,
    }


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Sync official plugin registry entries from agent-offload-plugins releases."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--tag", help="Release tag to sync (e.g. v0.4.0)")
    group.add_argument("--latest", action="store_true", help="Resolve latest release tag from GitHub API")
    parser.add_argument("--root", default=None, help="Override repository root directory")
    parser.add_argument("--pins-url", default=None, help="Override pins.json URL (loopback HTTP allowed for tests)")
    parser.add_argument("--tarball-base-url", default=None, help="Override tarball base URL (tests only)")
    parser.add_argument("--dry-run", action="store_true", help="Validate and report without writing files")
    parser.add_argument("--allow-downgrade", action="store_true", help="Allow lower SemVer than existing entry")
    parser.add_argument("--json-report", default=None, help="Write structured JSON sync report to this path")
    args = parser.parse_args(argv)

    root = pathlib.Path(args.root).resolve() if args.root else REPO_ROOT
    try:
        tag = resolve_latest_release_tag() if args.latest else str(args.tag)
        report = sync_official_plugins(
            tag=tag,
            root=root,
            pins_url=args.pins_url,
            tarball_base_url=args.tarball_base_url,
            dry_run=bool(args.dry_run),
            allow_downgrade=bool(args.allow_downgrade),
        )
    except SyncError as exc:
        print(f"[sync_official_plugins] ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json_report:
        out_path = pathlib.Path(args.json_report)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    print(
        f"[sync_official_plugins] OK tag={report['tag']} "
        f"changed={len(report['changed_plugins'])} "
        f"unchanged={len(report['unchanged_plugins'])} "
        f"safe_auto_merge={report['safe_auto_merge']}"
    )
    if report["review_reasons"]:
        print("[sync_official_plugins] review_reasons:")
        for r in report["review_reasons"]:
            print(f"  - {r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
