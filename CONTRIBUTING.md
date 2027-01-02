# Contributing & Engineering Workflow

Single source of truth for external contributors, maintainers, and local AI agents.

## 1. Issue-First & Triage Rules

- **Issue-First**: Open or get approval on an issue before sending large feature PRs. Unsolicited large code dumps or drive-by reformatting PRs are closed without review.
- **Bug vs Feature**:
  - **Bug**: Tracked solely in GitHub Issues (`bug`). Must include runtime environment (OS, host/orchestrator such as Antigravity under Mira / Claude Code / Codex / Cursor, AO version), Brain model + worker backend/model, exact repro steps/command, and expected vs actual behavior (follow `.github/ISSUE_TEMPLATE/bug_report.yml` for both external and internal issues).
  - **Feature**: High-level direction lives in `ROADMAP.md`; complex/multi-module specs live in `docs/specs/<slug>.md` (<=1 page: Goal, Contract, Non-Goals, Acceptance) and link from the GitHub Issue (`feature`). Small features keep acceptance criteria directly in the Issue.
- **Security**: Report vulnerabilities privately via **GitHub Security Advisories** — never via public issues.
- **Labels (3 orthogonal axes)**:
  - **Source / Triage**: `internal` (maintainer/local-agent filed), `triage` (auto-applied to all external issues; **never enters a Milestone and never auto-claimed by AI agents**), `confirmed` (maintainer-verified external issue, eligible for a Milestone).
  - **Type / Domain**: `bug`, `feature`, `ui`, `i18n`.
  - **Priority** (milestone issues only): `p0` (data corruption/security/blocker), `p1` (must-ship), `p2` (deferrable).

## 2. Branching, Blue-Green Worktrees & Cleanup

- **Trunk-Based (single permanent branch)**: `main` is the only permanent branch and must stay always green and releasable. No `develop` or permanent `release/*` branches.
- **Blue-Green Worktree Invariant (Maintainer / Local Agents)**: Never edit `main` directly (live plugin symlink). Develop every ticket in an isolated worktree:
  - `fix/<issue>-<slug>` | `feat/<issue>-<slug>` | `chore/release-vX.Y.Z`
  - `hotfix/vX.Y.Z` (temporary only when `main` holds unreleased next-minor work and an older tag needs a `p0` patch).
- **PR-First & Dual ReviewLoop (Every Issue / Feature Gets Its Own PR)**:
  - Develop every ticket in an isolated worktree (`fix/<issue>-<slug>`, `feat/<issue>-<slug>`, `chore/release-vX.Y.Z`) and run local unit tests.
  - Before opening/updating a PR, run a local **ReviewLoop** (`review-diff` -> Brain verifies real findings -> targeted fix + regression test -> re-verify, hard-capped at **2 rounds**).
  - Push the branch and open a dedicated GitHub PR (`gh pr create`) referencing `Fixes #N` plus the ReviewLoop summary and `⚡ AO` receipt. Wait for the fast core CI gate (`test.yml`: `ubuntu-latest` 3.11/3.12 + `windows-latest` 3.12 + `portal-build`) to pass before merging; add the `run-macos` PR label (or trigger `macos.yml` via `workflow_dispatch`) when changing macOS-specific paths (`macos.yml` also runs daily off-peak with automatic 0-step infra-acquisition retry via `macos-retry.yml`).
- **Parallel Branches**: Keep changes modular (independent stdlib modules + thin `offload.py` wiring). Rebase onto `origin/main` before merging if needed (`git fetch origin && git rebase origin/main`). Never bump `plugin.json`, `scripts/mcp_server.py`, or `CHANGELOG.md` versions inside `fix/` or `feat/` branches.
- **Cleanup**: Merge via **Squash and Merge** with `--delete-branch` (Conventional Commit title + `Fixes #N`), then remove the local worktree (`git worktree remove <path>`), sync `main` (`git fetch origin && git merge --ff-only origin/main`), and periodically run `git worktree prune`.

## 3. External PRs, AI Policy & Merge Gate

- **Fork -> PR**: External contributors fork, branch from `main`, and open a PR against `main`.
- **AI Disclosure & Proof of Understanding**: Disclose any AI tools used, explain *why* the fix works, and paste the exact local test command + output.
- **Hard Guardrails**: Zero third-party Python/Node runtime dependencies (100% stdlib). Maintain strict zero-trust boundaries against untrusted target repositories (never auto-trust repo-local scenes, guard policies, or shadowing native agent files without user-owned SHA-256 pinning). Preserve architecture & standing-prompt CI gates (`tests/test_architecture.py` leaf-module boundaries, zero `import offload` in siblings, `rules/AGENTS.md <= 2,200` chars). External PRs must not bump release versions, weaken `pre_tool_guard.py`/sandbox checks, or modify `.github/workflows/` without explicit discussion.
- **Maintainer Approval Gate**: **External PRs are NEVER merged without explicit maintainer approval.**
- **Safe Local Verification of External PRs**: Never run `gh pr checkout` in `main`. Inspect `.github/workflows/` and guard diffs first, then test in a disposable hook-disabled worktree with isolated state and stripped tokens:
  ```bash
  git -c core.hooksPath=/dev/null fetch origin pull/<PR>/head
  git -c core.hooksPath=/dev/null worktree add --detach ../agent-offload-pr-<PR> FETCH_HEAD
  env -u GH_TOKEN -u GITHUB_TOKEN AGENT_OFFLOAD_STATE_DIR="$(mktemp -d)" python3 -m unittest discover -s tests -q
  ```
- **Merge Strategy**: All changes (maintainer/local agents and external contributors alike) land via **Pull Request** + **Squash and Merge** after the fast core PR gate (`test.yml`) passes (plus opt-in `run-macos` / `macos.yml` when macOS-specific paths are modified; Conventional Commit title `feat(scope): ... (#PR)` + `Fixes #N`). Internal/maintainer PRs auto-merge once ReviewLoop and CI are green; external PRs strictly require explicit maintainer approval.

## 4. Agent Claim & Close Protocol

- Only claim issues matching `gh issue list --milestone <M> --label internal` or `--label confirmed` (never `triage`).
- Comment `Taking this: <hypothesis/plan>` before coding to prevent collisions.
- Reference `Fixes #N` in commit/PR; close with `Fixed in <sha>. Cause / Fix / Verified`.

## 5. SemVer, Tagging & CI/CD Release Pipeline

- **Mapping**: `fix:` (`bug`) -> **PATCH** (`v3.2.1`); `feat:` (`feature`) -> **MINOR** (`v3.3.0`); `feat!:` -> **MAJOR** (`v4.0.0`); `-rc.N`/`-alpha.N` -> auto-marked GitHub Prerelease.
- **Release Flow (Release-on-Fix & Internal Milestones)**:
  - **Release immediately after every completed change (no batching, no pausing to ask)**: Once any `fix:` (PATCH) or `feat:` (MINOR) PR or planned issue batch is merged into `main`, immediately cut `chore/release-vX.Y.Z`, run `build_mcpb.py --sync-server-json` + `sync_docs_ssot.py --check` + `check_release.py --tag vX.Y.Z` + tests, merge the release PR once CI is green, push the annotated tag, and verify Release / Pages workflows pass.
  1. Create a `chore/release-vX.Y.Z` worktree -> bump `plugin.json`, `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `scripts/mcp_server.py`, `skills/agent-offload/SKILL.md`, `CHANGELOG.md`, `website/src/i18n/zh/changelog-highlights.md`, `ROADMAP.md` & `website/src/i18n/zh/roadmap.md` (when applicable), `README*.md`, and version tests (`tests/test_agent_offload.py`), then run `python3 scripts/build_mcpb.py --sync-server-json` -> run `python3 scripts/check_release.py --tag vX.Y.Z` + full tests -> open release PR, wait for cross-platform CI green, and merge into `main`.
  2. Pull `origin/main` and push annotated tag: `git tag -a vX.Y.Z -m "Release vX.Y.Z" && git push origin vX.Y.Z` -> triggers `release.yml` (cross-platform verify + tarball + `SHA256SUMS.txt` + GitHub Release).
  3. Close milestone (if any); restart local host session to reload MCP/hooks and verify with `python3 scripts/offload.py doctor`.
- **Immutability & Hotfix**: Never delete or force-push published `v*` tags (rerun failed runner flakes via `gh run rerun --failed`; ship `vX.Y.(Z+1)` for real defects). For `hotfix/vX.Y.Z` off an old tag, bump versions only on the hotfix branch, tag there, and `cherry-pick` only the code-fix commit back to `main`.
