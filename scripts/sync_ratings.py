#!/usr/bin/env python3
"""Zero-ops Layer-2 Marketplace Ratings aggregator (Option A: GitHub Discussions).

Implements Issue #218 (M4-3) per docs/specs/plugins/pre-m4-spike-report.md §3
and docs/specs/plugins/03-marketplace-governance-and-ratings.md §3:
- 100% Python 3.10+ stdlib (zero external packages, zero OAuth secrets).
- Queries GitHub Discussions GraphQL API under category ``Plugin Ratings``
  (or reads a local fixture JSON for deterministic offline testing).
- Anti-Sybil: requires GitHub account age >= 30 days (``author.createdAt``).
- Deduplication: 1 vote per ``(github_login, plugin_id)``; latest comment wins.
- Deterministic output compatible with ``registry/plugins/*/*.json`` ``ratings`` slot.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
DEFAULT_REPO = "JazzuLu/agent-offload"
DEFAULT_CATEGORY = "Plugin Ratings"
MIN_ACCOUNT_AGE_DAYS = 30
GRAPHQL_URL = "https://api.github.com/graphql"
MAX_GRAPHQL_BYTES = 10 * 1024 * 1024  # 10 MiB hard cap against OOM / DoS


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects so GITHUB_TOKEN is never forwarded off api.github.com."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise urllib.error.HTTPError(req.full_url, code, f"Refusing HTTP redirect ({code})", headers, fp)


def _valid_discussion_url(raw_url: Any, repo: str) -> str | None:
    if not isinstance(raw_url, str):
        return None
    url = raw_url.strip()
    expected_prefix = f"https://github.com/{repo.strip().lower()}/discussions/"
    if url.lower().startswith(expected_prefix) and not any(ch in url for ch in ("\r", "\n", " ")):
        return url
    return None

_PLUGIN_TAG_RE = re.compile(r"\[plugin:([a-z0-9._-]+/[a-z0-9._/-]+)\]", re.IGNORECASE)
_RATING_RE = re.compile(r"(?:^|\b)(?:rating|stars?)\s*[:=]\s*([1-5](?:\.\d+)?)(?:\s*/\s*5)?\b", re.IGNORECASE | re.MULTILINE)
_RELIABILITY_RE = re.compile(r"\breliability\s*[:=]\s*([1-5](?:\.\d+)?)\b", re.IGNORECASE)
_QUOTA_RE = re.compile(r"\bquota_value\s*[:=]\s*([1-5](?:\.\d+)?)\b", re.IGNORECASE)
_SETUP_RE = re.compile(r"\bsetup_ease\s*[:=]\s*([1-5](?:\.\d+)?)\b", re.IGNORECASE)
_COMPAT_RE = re.compile(r"\bcompat\s*[:=]\s*(works|broken)\b", re.IGNORECASE)
_AO_VER_RE = re.compile(r"\bao_version\s*[:=]\s*v?(\d+\.\d+\.\d+)\b", re.IGNORECASE)


def _parse_iso_utc(raw: str | None) -> dt.datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    txt = raw.strip()
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(txt)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def extract_plugin_id(discussion: dict[str, Any]) -> str | None:
    """Extract canonical plugin ID from Discussion title or body ``[plugin:<id>]``."""
    for field in (discussion.get("title"), discussion.get("body")):
        if isinstance(field, str):
            m = _PLUGIN_TAG_RE.search(field)
            if m:
                return m.group(1).strip().lower()
    return None


def parse_vote_comment(body: str) -> dict[str, Any] | None:
    """Parse structured rating & compatibility vote from a Discussion comment body."""
    if not isinstance(body, str) or not body.strip():
        return None
    m_rating = _RATING_RE.search(body)
    m_compat = _COMPAT_RE.search(body)
    if not m_rating and not m_compat:
        return None

    rating_val: float | None = None
    if m_rating:
        val = float(m_rating.group(1))
        if 1.0 <= val <= 5.0:
            rating_val = round(val, 2)

    def _opt_score(pat: re.Pattern[str]) -> float | None:
        m = pat.search(body)
        if not m:
            return None
        v = float(m.group(1))
        return round(v, 2) if 1.0 <= v <= 5.0 else None

    compat_val = m_compat.group(1).lower() if m_compat else None
    m_ver = _AO_VER_RE.search(body)
    ao_ver = m_ver.group(1) if m_ver else None

    if rating_val is None and compat_val is None:
        return None

    return {
        "rating": rating_val,
        "reliability": _opt_score(_RELIABILITY_RE),
        "quota_value": _opt_score(_QUOTA_RE),
        "setup_ease": _opt_score(_SETUP_RE),
        "compat": compat_val,
        "ao_version": ao_ver,
    }


def _avg_or_none(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 2)


def aggregate_discussions(
    discussions: list[dict[str, Any]],
    *,
    now: dt.datetime | None = None,
    min_account_age_days: int = MIN_ACCOUNT_AGE_DAYS,
    repo: str = DEFAULT_REPO,
) -> dict[str, dict[str, Any]]:
    """Aggregate GitHub Discussions into Layer-2 ``ratings`` blocks per plugin ID."""
    ref_now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    min_age = dt.timedelta(days=max(0, int(min_account_age_days)))

    # Map plugin_id -> { "url": str | None, "votes": { login: (created_dt, parsed_vote) } }
    by_plugin: dict[str, dict[str, Any]] = {}

    for disc in discussions:
        if not isinstance(disc, dict):
            continue
        pid = extract_plugin_id(disc)
        if not pid:
            continue
        safe_url = _valid_discussion_url(disc.get("url"), repo)
        entry = by_plugin.setdefault(pid, {"url": safe_url, "votes": {}})
        if safe_url and not entry["url"]:
            entry["url"] = safe_url

        comments_raw = disc.get("comments")
        if isinstance(comments_raw, dict):
            nodes = comments_raw.get("nodes") or []
        elif isinstance(comments_raw, list):
            nodes = comments_raw
        else:
            nodes = []

        for comment in nodes:
            if not isinstance(comment, dict):
                continue
            author = comment.get("author")
            if not isinstance(author, dict):
                continue
            login = str(author.get("login") or "").strip().lower()
            if not login:
                continue
            acct_created = _parse_iso_utc(author.get("createdAt"))
            if acct_created is None or (ref_now - acct_created) < min_age:
                continue
            parsed = parse_vote_comment(str(comment.get("body") or ""))
            if parsed is None:
                continue
            comment_created = _parse_iso_utc(comment.get("createdAt")) or dt.datetime.min.replace(tzinfo=dt.timezone.utc)
            prev = entry["votes"].get(login)
            if prev is None or comment_created >= prev[0]:
                entry["votes"][login] = (comment_created, parsed)

    out: dict[str, dict[str, Any]] = {}
    for pid in sorted(by_plugin.keys()):
        info = by_plugin[pid]
        ordered_votes = [
            v
            for _, (_, v) in sorted(
                info["votes"].items(),
                key=lambda item: (item[1][0], item[0]),
            )
        ]
        ratings_vals = [v["rating"] for v in ordered_votes if v["rating"] is not None]
        rel_vals = [v["reliability"] for v in ordered_votes if v["reliability"] is not None]
        quota_vals = [v["quota_value"] for v in ordered_votes if v["quota_value"] is not None]
        setup_vals = [v["setup_ease"] for v in ordered_votes if v["setup_ease"] is not None]
        works = sum(1 for v in ordered_votes if v["compat"] == "works")
        broken = sum(1 for v in ordered_votes if v["compat"] == "broken")
        ao_versions = [v["ao_version"] for v in ordered_votes if v["ao_version"]]
        latest_ao_ver = ao_versions[-1] if ao_versions else None

        out[pid] = {
            "schema_version": 1,
            "provider": "github-discussions",
            "average": _avg_or_none(ratings_vals),
            "count": len(ratings_vals),
            "breakdown": {
                "reliability": _avg_or_none(rel_vals),
                "quota_value": _avg_or_none(quota_vals),
                "setup_ease": _avg_or_none(setup_vals),
            },
            "compat_votes": {
                "works": works,
                "broken": broken,
                "for_ao_version": latest_ao_ver,
            },
            "ratings_ref": info["url"],
        }
    return out


def default_discussion_url(repo: str, plugin_id: str) -> str:
    """Fallback pre-filled GitHub Discussions URL when no Discussion exists yet."""
    title = urllib.parse.quote(f"[plugin:{plugin_id}] Community Rating & Compatibility")
    return f"https://github.com/{repo}/discussions/new?category=plugin-ratings&title={title}"


def fetch_github_discussions(repo: str, category_name: str, token: str) -> list[dict[str, Any]]:
    """Fetch Discussions + comment author ages via GitHub GraphQL API (stdlib only)."""
    if "/" not in repo:
        raise ValueError(f"Invalid repo format (expected owner/name): {repo!r}")
    owner, name = repo.split("/", 1)
    query = """
    query($owner: String!, $name: String!, $cursor: String) {
      repository(owner: $owner, name: $name) {
        discussions(first: 50, after: $cursor, orderBy: {field: UPDATED_AT, direction: DESC}) {
          pageInfo { hasNextPage endCursor }
          nodes {
            title
            body
            url
            category { name }
            comments(first: 100) {
              nodes {
                body
                createdAt
                author {
                  login
                  ... on User { createdAt }
                }
              }
            }
          }
        }
      }
    }
    """
    discussions: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        payload = json.dumps({"query": query, "variables": {"owner": owner, "name": name, "cursor": cursor}}).encode("utf-8")
        req = urllib.request.Request(
            GRAPHQL_URL,
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "agent-offload-ratings-sync/1.0",
            },
        )
        opener = urllib.request.build_opener(_NoRedirectHandler())
        with opener.open(req, timeout=20.0) as resp:
            raw = resp.read(MAX_GRAPHQL_BYTES + 1)
            if len(raw) > MAX_GRAPHQL_BYTES:
                raise RuntimeError(f"GitHub GraphQL response exceeds {MAX_GRAPHQL_BYTES} byte safety cap")
            data = json.loads(raw.decode("utf-8"))
        if data.get("errors"):
            raise RuntimeError(f"GitHub GraphQL error: {data['errors']}")
        disc_conn = (((data.get("data") or {}).get("repository") or {}).get("discussions") or {})
        for node in disc_conn.get("nodes") or []:
            cat = ((node or {}).get("category") or {}).get("name") or ""
            if cat.strip().lower() == category_name.strip().lower():
                discussions.append(node)
        page_info = disc_conn.get("pageInfo") or {}
        if not page_info.get("hasNextPage") or not page_info.get("endCursor"):
            break
        cursor = str(page_info["endCursor"])
    return discussions


def apply_ratings_to_registry(
    ratings_by_id: dict[str, dict[str, Any]],
    *,
    root: pathlib.Path = REPO_ROOT,
    repo: str = DEFAULT_REPO,
) -> int:
    """Write aggregated Layer-2 ratings into ``registry/plugins/*/*.json`` deterministically."""
    plugins_root = root / "registry" / "plugins"
    updated = 0
    for sub in ("builtin", "official", "community"):
        sdir = plugins_root / sub
        if not sdir.is_dir():
            continue
        for jf in sorted(sdir.glob("*.json")):
            if jf.is_symlink():
                continue
            entry = json.loads(jf.read_text(encoding="utf-8"))
            pid = str(entry.get("id") or "")
            if not pid:
                continue
            agg = ratings_by_id.get(pid)
            if agg is None:
                agg = {
                    "schema_version": 1,
                    "provider": "github-discussions",
                    "average": None,
                    "count": 0,
                    "breakdown": {"reliability": None, "quota_value": None, "setup_ease": None},
                    "compat_votes": {"works": 0, "broken": 0, "for_ao_version": None},
                    "ratings_ref": default_discussion_url(repo, pid),
                }
            elif not agg.get("ratings_ref"):
                agg = {**agg, "ratings_ref": default_discussion_url(repo, pid)}

            if entry.get("ratings") != agg:
                entry["ratings"] = agg
                rendered = json.dumps(entry, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
                tmp = jf.with_suffix(".json.tmp")
                tmp.write_text(rendered, encoding="utf-8", newline="\n")
                os.replace(tmp, jf)
                updated += 1
    return updated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aggregate GitHub Discussions Plugin Ratings (Layer-2).")
    parser.add_argument("--repo", default=DEFAULT_REPO, help="GitHub repository (owner/name)")
    parser.add_argument("--category", default=DEFAULT_CATEGORY, help="GitHub Discussions category name")
    parser.add_argument("--fixture", default=None, help="Offline JSON fixture of Discussions for testing")
    parser.add_argument("--init", action="store_true", help="Initialize github-discussions provider & refs without network")
    parser.add_argument("--apply", action="store_true", help="Update registry/plugins/*/*.json in place")
    parser.add_argument("--root", default=None, help="Override repository root directory")
    args = parser.parse_args(argv)

    root = pathlib.Path(args.root).resolve() if args.root else REPO_ROOT
    if args.init:
        discussions = []
    elif args.fixture:
        discussions = json.loads(pathlib.Path(args.fixture).read_text(encoding="utf-8"))
        if isinstance(discussions, dict):
            discussions = discussions.get("discussions") or []
    else:
        token = (os.environ.get("GITHUB_TOKEN") or "").strip()
        if not token:
            print("[sync_ratings] ERROR: GITHUB_TOKEN is required (or pass --fixture for offline mode).", file=sys.stderr)
            return 1
        discussions = fetch_github_discussions(args.repo, args.category, token)

    ratings = aggregate_discussions(discussions, repo=args.repo)
    if args.apply:
        count = apply_ratings_to_registry(ratings, root=root, repo=args.repo)
        print(f"[sync_ratings] OK: aggregated {len(ratings)} discussion(s), updated {count} registry file(s).")
    else:
        print(json.dumps(ratings, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
