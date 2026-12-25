/**
 * Zero-dependency Pi runtime guard extension for agent-offload (v1.6).
 *
 * Enforces deterministic boundaries that prompts alone cannot guarantee:
 * 1. Wrap-up Gate: blocks further exploration tools once the soft time/turn
 *    budget expires so the worker emits its final report instead of getting
 *    SIGKILLed with zero output after burning 150k tokens.
 * 2. Cross-Platform Path Sandbox: normalizes Windows `\` separators and drive
 *    casing before checking cwd containment, forbidden segments (`node_modules`,
 *    `.git`, install dirs), and sensitive credential paths (`~/.ssh`, `~/.aws`,
 *    `.env`, keys) across ALL modes (`research`, `fast`, `exec`).
 * 3. Runtime Write-Scope Enforcement (`exec` / `scoped-write`): blocks writes
 *    outside `cwd`, sensitive files, and undeclared paths when `PI_GUARD_WRITE_SCOPE`
 *    is provided.
 * 4. Hardened Read-Only Bash (`research`/`fast`): blocks mutating shell commands
 *    including path-prefixed `/bin/rm`, `patch`, `git apply`, `python3 -c`,
 *    `node -e`, `perl -e`, `ruby -e`, redirections, and sensitive path access.
 */

import fs from "node:fs";
import path from "node:path";

export function normalizeSlashPath(raw: string): string {
  let s = String(raw || "").trim().replace(/\\/g, "/");
  // Collapse redundant slashes while preserving UNC prefix if present
  if (s.startsWith("//")) {
    s = "//" + s.slice(2).replace(/\/+/g, "/");
  } else {
    s = s.replace(/\/+/g, "/");
  }
  // Normalize Windows drive letter casing (C:/... -> c:/...)
  if (/^[A-Za-z]:\//.test(s) || /^[A-Za-z]:$/.test(s)) {
    s = s[0].toLowerCase() + s.slice(1);
  }
  if (s.length > 1 && s.endsWith("/") && !/^[a-z]:\/$/.test(s)) {
    s = s.slice(0, -1);
  }
  return s;
}

function isWindowsAbs(normPath: string): boolean {
  return /^[a-z]:(?:\/|$)/i.test(normPath) || normPath.startsWith("//");
}

function isPosixRootOnly(normPath: string): boolean {
  return normPath.startsWith("/") && !normPath.startsWith("//");
}

function isAnyAbs(raw: string): boolean {
  const norm = normalizeSlashPath(raw);
  return path.isAbsolute(raw) || norm.startsWith("/") || isWindowsAbs(norm);
}

function safeRealpath(p: string): string {
  const norm = normalizeSlashPath(p);
  // Avoid calling host path.resolve on foreign-OS absolute paths in cross-platform unit tests
  if (isWindowsAbs(norm) && process.platform !== "win32") {
    return path.posix.normalize(norm);
  }
  if (isPosixRootOnly(norm) && process.platform === "win32") {
    return path.posix.normalize(norm);
  }
  try {
    return normalizeSlashPath(fs.realpathSync(p));
  } catch {
    // Target may not exist yet (e.g. new file inside a symlinked parent dir).
    // Walk up to the nearest existing ancestor and realpath it so symlink escapes fail closed.
    const absTarget = path.resolve(p);
    let cur = absTarget;
    const tail: string[] = [];
    for (let i = 0; i < 64; i++) {
      const parent = path.dirname(cur);
      if (parent === cur) {
        break;
      }
      tail.unshift(path.basename(cur));
      cur = parent;
      try {
        const realAncestor = fs.realpathSync(cur);
        return normalizeSlashPath(path.join(realAncestor, ...tail));
      } catch {
        // Keep walking up until an existing ancestor is found.
      }
    }
    return normalizeSlashPath(absTarget);
  }
}

export function resolveAgainstCwd(rawPath: string, guardCwd: string): string {
  const normRaw = normalizeSlashPath(rawPath);
  const normCwd = normalizeSlashPath(guardCwd);
  if (isWindowsAbs(normRaw) && process.platform !== "win32") {
    return path.posix.normalize(normRaw);
  }
  if (isWindowsAbs(normCwd) && !isAnyAbs(rawPath) && process.platform !== "win32") {
    return path.posix.normalize(normCwd + "/" + normRaw);
  }
  if (isPosixRootOnly(normRaw) && process.platform === "win32") {
    return path.posix.normalize(normRaw);
  }
  if (isPosixRootOnly(normCwd) && !isAnyAbs(rawPath) && process.platform === "win32") {
    return path.posix.normalize(normCwd + "/" + normRaw);
  }
  return safeRealpath(path.isAbsolute(rawPath) ? rawPath : path.resolve(guardCwd, rawPath));
}

export function isUnder(target: string, root: string): boolean {
  const t = normalizeSlashPath(target);
  const r = normalizeSlashPath(root);
  if (isWindowsAbs(t) || isWindowsAbs(r)) {
    const tl = t.toLowerCase();
    const rl = r.toLowerCase();
    return tl === rl || tl.startsWith(rl.endsWith("/") ? rl : rl + "/");
  }
  const rel = path.posix.relative(r, t);
  return rel === "" || (!rel.startsWith("..") && !path.posix.isAbsolute(rel));
}

const FORBIDDEN_SEGMENTS = [
  "/node_modules/",
  "/.git/",
  "/opt/homebrew/",
  "/.pi/agent/install/",
  "/usr/local/cellar/",
  "/library/frameworks/",
  "/appdata/roaming/npm/node_modules/",
];

const SENSITIVE_PATH_PATTERNS: RegExp[] = [
  /(?:^|\/)\.env(?:\.|$)/i,
  /\.(?:pem|key|p12|pfx|kdbx)$/i,
  /(?:^|\/)(?:id_rsa|id_ed25519|id_ecdsa|credentials\.json|secrets?\.(?:json|ya?ml|toml))$/i,
  /(?:^|\/)\.(?:ssh|aws|gnupg)(?:\/|$)/i,
  /(?:^|\/)(?:\.npmrc|\.netrc|\.pypirc|\.git-credentials|\.kube\/config)$/i,
];

const BASH_SENSITIVE_PATTERNS: Array<[RegExp, string]> = [
  [/(?:^|[\s"'`=:(])~?\/?\.ssh(?:\/|[\s"'`]|$)/i, "~/.ssh credential path"],
  [/(?:^|[\s"'`=:(])~?\/?\.aws(?:\/|[\s"'`]|$)/i, "~/.aws credential path"],
  [/(?:^|[\s"'`=:(])~?\/?\.gnupg(?:\/|[\s"'`]|$)/i, "~/.gnupg credential path"],
  [/(?:^|[\s"'`=/(:])\.env(?:\.[A-Za-z0-9_.-]+)?(?:[\s"'`;&|)]|$)/i, ".env secret file"],
  [/(?:^|[\s"'`=/(:])(?:id_rsa|id_ed25519|id_ecdsa|credentials\.json|\.netrc|\.npmrc|\.pypirc|\.git-credentials)(?:[\s"'`;&|)]|$)/i, "credential file"],
  [/(?:^|[\s"'`=/(:])\.kube\/config(?:[\s"'`;&|)]|$)/i, ".kube/config credential file"],
];

export function isSensitivePath(rawPath: string): boolean {
  const norm = normalizeSlashPath(rawPath);
  return SENSITIVE_PATH_PATTERNS.some((re) => re.test(norm));
}

const PATH_TOOLS = new Set(["read", "find", "grep", "ls", "fffind", "ffgrep"]);
const WRITE_TOOLS = new Set(["write", "edit", "write_file", "edit_file", "multi_edit", "apply_patch", "delete", "remove"]);
const EXPLORATION_TOOLS = new Set(["read", "find", "grep", "ls", "fffind", "ffgrep", "web_search", "fetch_url"]);

function parsePathList(rawJson: string | undefined, guardCwd: string): string[] {
  try {
    const parsed = JSON.parse(rawJson || "[]");
    if (Array.isArray(parsed)) {
      return parsed
        .filter((x): x is string => typeof x === "string" && x.trim().length > 0)
        .map((x) => resolveAgainstCwd(x, guardCwd));
    }
  } catch {
    // ignore malformed env json
  }
  return [];
}

function isInList(target: string, list: string[]): boolean {
  for (const allowed of list) {
    if (target === allowed || isUnder(target, allowed)) {
      return true;
    }
  }
  return false;
}

export function checkPathAllowed(
  rawPath: string,
  guardCwd: string,
  allowedPaths: string[] = [],
): string | null {
  if (isSensitivePath(rawPath)) {
    return `SENSITIVE_BLOCKED: '${rawPath}' matches a blocked credential/secret path.`;
  }
  const resolved = resolveAgainstCwd(rawPath, guardCwd);
  if (isSensitivePath(resolved)) {
    return `SENSITIVE_BLOCKED: '${rawPath}' resolves to a blocked credential/secret path.`;
  }
  if (isInList(resolved, allowedPaths)) {
    return null;
  }
  const lower = (normalizeSlashPath(resolved) + "/").toLowerCase();
  for (const seg of FORBIDDEN_SEGMENTS) {
    if (lower.includes(seg)) {
      return `SCOPE_BLOCKED: '${rawPath}' enters forbidden dependency/system path (${seg.trim()}). Stay strictly within scoped repo files.`;
    }
  }
  if (!isUnder(resolved, guardCwd)) {
    return `SCOPE_BLOCKED: '${rawPath}' is outside cwd (${guardCwd}). Only inspect files inside cwd or explicitly listed priority files.`;
  }
  return null;
}

export function checkWriteScopeAllowed(
  rawPath: string,
  guardCwd: string,
  writeScope: string[] = [],
): string | null {
  if (isSensitivePath(rawPath)) {
    return `SENSITIVE_BLOCKED: '${rawPath}' matches a blocked credential/secret path.`;
  }
  const resolved = resolveAgainstCwd(rawPath, guardCwd);
  if (isSensitivePath(resolved)) {
    return `SENSITIVE_BLOCKED: '${rawPath}' resolves to a blocked credential/secret path.`;
  }
  if (!isUnder(resolved, guardCwd)) {
    return `WRITE_SCOPE_BLOCKED: '${rawPath}' is outside cwd (${guardCwd}).`;
  }
  const lower = (normalizeSlashPath(resolved) + "/").toLowerCase();
  for (const seg of FORBIDDEN_SEGMENTS) {
    if (lower.includes(seg)) {
      return `WRITE_SCOPE_BLOCKED: '${rawPath}' enters forbidden path (${seg.trim()}).`;
    }
  }
  if (writeScope.length > 0 && !isInList(resolved, writeScope)) {
    return `WRITE_SCOPE_BLOCKED: '${rawPath}' is outside declared exec write scope (${writeScope.length} allowed path(s)).`;
  }
  return null;
}

export function isMutatingBash(cmd: string): string | null {
  // Normalize backslashes for path-prefixed commands and strip ONLY benign stderr/stdout fd dups
  const norm = String(cmd || "").replace(/\\/g, "/");
  const cleaned = norm
    .replace(/\b2\s*>\s*(?:&1|\/dev\/null)\b/g, "")
    .replace(/\b1\s*>\s*&2\b/g, "");
  if (/(?:^|[^<])>>?/.test(cleaned) || /(?:^|[;&|(\n])\s*(?:[^\s;&|]*\/)?tee\b/i.test(cleaned)) {
    return "output redirection / tee";
  }
  const patterns: Array<[RegExp, string]> = [
    [/(?:^|[;&|(\n])\s*(?:(?:env|command|exec|busybox|nohup|timeout|xargs)\s+(?:[^\n;&|]*\s+)?)?(?:[^\s;&|]*\/)?(?:rm|rmdir|mv|cp|chmod|chown|mkdir|touch|truncate|dd|ln|install|del|erase|xcopy|robocopy)\b/i, "filesystem mutation"],
    [/(?:^|[;&|(\n])\s*(?:(?:env|command|exec|busybox|xargs)\s+(?:[^\n;&|]*\s+)?)?(?:[^\s;&|]*\/)?patch\b/i, "patch file mutation"],
    [/(?:^|[;&|(\n])\s*(?:[^\s;&|]*\/)?(?:sh|bash|zsh|dash|ksh|fish)\s+[^\n]*-c\b/i, "nested shell wrapper"],
    [/(?:^|[;&|(\n])\s*(?:[^\s;&|]*\/)?(?:cmd(?:\.exe)?\s+\/c|powershell(?:\.exe)?|pwsh(?:\.exe)?)\b/i, "Windows shell execution"],
    [/(?:^|[;&|(\n])\s*(?:[^\s;&|]*\/)?(?:python3?|py)\s+[^\n]*(?:-c\b|<<)/i, "inline python execution"],
    [/(?:^|[;&|(\n])\s*(?:[^\s;&|]*\/)?(?:node|deno|bun)\s+[^\n]*(?:-e|--eval|-p|--print|<<)/i, "inline js/ts execution"],
    [/(?:^|[;&|(\n])\s*(?:[^\s;&|]*\/)?(?:perl|ruby)\s+[^\n]*(?:-e\b|<<)/i, "inline script execution"],
    [/\bsed\s+[^\n]*-i\b|\bperl\s+[^\n]*-i\b/i, "in-place file edit"],
    [/\bgit\b(?:\s+(?:-[Cc]\s+\S+|--git-dir(?:=\S+|\s+\S+)|--work-tree(?:=\S+|\s+\S+)|--no-optional-locks))*\s+(?:apply|add|commit|push|pull|fetch|reset|checkout|switch|clean|merge|rebase|cherry-pick|stash|tag|rm|mv|branch(?:\s+[^\n;&|]*?)?\s+(?:-[a-zA-Z]*[dDmMcCfu][a-zA-Z]*|--(?:delete|move|copy|force|set-upstream-to|unset-upstream|edit-description)))\b/i, "mutating git command"],
    [/\b(?:npm|pnpm|yarn|pip|pip3|brew)\s+(?:install|uninstall|remove|upgrade|update|publish)\b/i, "package mutation"],
    [/\bfind\b[^\n]*(?:-delete|-exec|-execdir|-ok)\b/i, "mutating find action"],
    [/\bcurl\b[^\n]*(?:\s-[oO]\b|\s--output\b|\s-X\s*(?:POST|PUT|DELETE|PATCH)\b)/i, "mutating/download curl"],
    [/\.(?:write_text|write_bytes|unlink|rmdir)\s*\(|\bopen\s*\([^)]*['"][wa+]/, "scripted file write"],
  ];
  for (const [re, label] of patterns) {
    if (re.test(cleaned)) {
      return label;
    }
  }
  return null;
}

export function checkBashScope(cmd: string, allowedPaths: string[] = []): string | null {
  const norm = String(cmd || "").replace(/\\/g, "/");
  for (const [re, label] of BASH_SENSITIVE_PATTERNS) {
    if (re.test(norm)) {
      return `bash references sensitive ${label}`;
    }
  }
  const lower = norm.toLowerCase();
  const blockedPrefixes = [
    "/etc/",
    "/opt/homebrew/",
    "/.pi/agent/install/",
    "/usr/local/cellar/",
    "/node_modules/",
    "/appdata/roaming/npm/node_modules/",
  ];
  for (const seg of blockedPrefixes) {
    if (lower.includes(seg)) {
      const allowed = allowedPaths.some((a) => normalizeSlashPath(a).toLowerCase().includes(seg.slice(0, -1)));
      if (!allowed) {
        return `bash references forbidden/out-of-scope path (${seg})`;
      }
    }
  }
  return null;
}

function extractCandidatePaths(input: Record<string, unknown>): string[] {
  const candidates: string[] = [];
  for (const key of ["path", "file_path", "target_file", "file", "dir", "directory", "cwd"]) {
    const val = input[key];
    if (typeof val === "string" && val.trim()) {
      candidates.push(val.trim());
    }
  }
  if (Array.isArray(input.paths)) {
    for (const p of input.paths) {
      if (typeof p === "string" && p.trim()) {
        candidates.push(p.trim());
      }
    }
  }
  return candidates;
}

export interface GuardConfig {
  mode: string;
  cwd: string;
  allowedPaths: string[];
  writeScope: string[];
  wrapupAtMs: number;
  maxTurns: number;
  hardWrapMs: number;
  briefMaxChars: number;
  warnBeforeMs?: number;
  stallRepeatFailThreshold?: number;
  stallZeroProgressThreshold?: number;
}

export function normalizeStallError(text: string): string {
  const s = String(text || "")
    .replace(/\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\b/g, "<ts>")
    .replace(/\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b/g, "<time>")
    .replace(/0x[0-9a-fA-F]+/g, "<hex>")
    .replace(/\b\d+(?:\.\d+)?\s*(?:ms|s|sec|seconds)\b/gi, "<dur>")
    .replace(/\bpid[=: ]+\d+\b/gi, "pid=<n>")
    .replace(/\s+/g, " ")
    .trim()
    .toLowerCase();
  return s.slice(0, 160);
}

export function buildToolCallSignature(toolName: string, input: Record<string, unknown>): string {
  const name = String(toolName || "").trim().toLowerCase();
  if (name === "bash" && typeof input.command === "string") {
    return `bash:${input.command.replace(/\s+/g, " ").trim().slice(0, 160)}`;
  }
  const paths = extractCandidatePaths(input).map((p) => normalizeSlashPath(p));
  const extras: string[] = [];
  if (typeof input.pattern === "string" && input.pattern.trim()) {
    extras.push(`pat=${input.pattern.trim().slice(0, 80)}`);
  }
  if (typeof input.query === "string" && input.query.trim()) {
    extras.push(`q=${input.query.trim().slice(0, 80)}`);
  }
  if (input.offset !== undefined && input.offset !== null) {
    extras.push(`off=${String(input.offset)}`);
  }
  if (input.limit !== undefined && input.limit !== null) {
    extras.push(`lim=${String(input.limit)}`);
  }
  if (input.start_line !== undefined && input.start_line !== null) {
    extras.push(`s=${String(input.start_line)}`);
  }
  if (input.end_line !== undefined && input.end_line !== null) {
    extras.push(`e=${String(input.end_line)}`);
  }
  const suffix = extras.length > 0 ? `|${extras.join("&")}` : "";
  if (paths.length > 0) {
    return `${name}:${paths.join(",")}${suffix}`;
  }
  if (extras.length > 0) {
    return `${name}:${extras.join("&")}`;
  }
  return name;
}

function extractResultText(event: any): string {
  if (!event) return "";
  if (typeof event.error === "string" && event.error.trim()) return event.error.trim();
  if (typeof event.text === "string" && event.text.trim()) return event.text.trim();
  if (Array.isArray(event.content)) {
    return event.content
      .filter((b: any) => b && b.type === "text" && typeof b.text === "string")
      .map((b: any) => b.text)
      .join("\n")
      .trim();
  }
  return "";
}

const TOOL_ERROR_RE =
  /(?:^|\n)\s*(?:error:|traceback \(most recent call last\):|command exited with code [1-9]\d*|exit code:?\s*[1-9]\d*|failed|exception:|syntaxerror|typeerror|assertionerror|permission denied|no such file or directory)/i;

function isToolResultFailure(event: any, text: string, toolName: string = ""): boolean {
  if (!event) return false;
  if (event.isError === true || event.is_error === true || event.ok === false) {
    return true;
  }
  if (typeof event.exitCode === "number") {
    return event.exitCode !== 0;
  }
  if (typeof event.exit_code === "number") {
    return event.exit_code !== 0;
  }
  if (typeof event.error === "string" && event.error.trim().length > 0) {
    return true;
  }
  if (event.isError === false || event.is_error === false || event.ok === true) {
    return false;
  }
  // Never regex-match source/log contents returned by read/search tools as tool failures.
  if (toolName && PATH_TOOLS.has(toolName.toLowerCase())) {
    return false;
  }
  return Boolean(text && TOOL_ERROR_RE.test(text));
}

export interface GuardRuntimeActions {
  setActiveTools?: (toolNames: string[]) => void;
  setThinkingLevel?: (level: string) => void;
  getActiveTools?: () => string[];
}

function setThinkingWithFallback(
  actions: GuardRuntimeActions | undefined,
  levels: readonly string[],
): string | null {
  if (!actions?.setThinkingLevel) {
    return null;
  }
  for (const lvl of levels) {
    try {
      actions.setThinkingLevel(lvl);
      return lvl;
    } catch {
      // Try next supported fallback level on older/clamped runtimes.
    }
  }
  return null;
}

export function createGuardHandler(cfg: GuardConfig, actions?: GuardRuntimeActions) {
  let turnCount = 0;
  let hardWrapActivated = false;
  let execSoftWrapActivated = false;
  let preWrapWarned = false;
  let toolWrapNotified = false;
  let contextWrapInjected = false;
  let stallDetected = false;
  let stallReason = "";
  let lastCallSig = "";
  let repeatCallCount = 0;
  let lastFailSig = "";
  let repeatFailCount = 0;
  let lastErrorExcerpt = "";
  const attemptedSigs: string[] = [];
  const warnBeforeMs =
    typeof cfg.warnBeforeMs === "number" && Number.isFinite(cfg.warnBeforeMs) && cfg.warnBeforeMs >= 0
      ? cfg.warnBeforeMs
      : 12000;
  const stallRepeatFailThreshold =
    typeof cfg.stallRepeatFailThreshold === "number" && Number.isFinite(cfg.stallRepeatFailThreshold)
      ? Math.max(0, Math.floor(cfg.stallRepeatFailThreshold))
      : 3;
  const stallZeroProgressThreshold =
    typeof cfg.stallZeroProgressThreshold === "number" && Number.isFinite(cfg.stallZeroProgressThreshold)
      ? Math.max(0, Math.floor(cfg.stallZeroProgressThreshold))
      : 4;

  function recordAttempt(sig: string): void {
    if (!sig) return;
    if (attemptedSigs[attemptedSigs.length - 1] !== sig) {
      attemptedSigs.push(sig);
      if (attemptedSigs.length > 6) {
        attemptedSigs.shift();
      }
    }
  }

  function isSoftWrap(nowMs: number): boolean {
    if (stallDetected) {
      return true;
    }
    const timeExpired = cfg.wrapupAtMs > 0 && nowMs >= cfg.wrapupAtMs;
    const turnsExpired = cfg.maxTurns > 0 && turnCount >= cfg.maxTurns;
    return timeExpired || turnsExpired;
  }

  function isHardWrap(nowMs: number): boolean {
    if (stallDetected) {
      return true;
    }
    if (cfg.mode !== "exec") {
      return isSoftWrap(nowMs);
    }
    const timeHard = cfg.wrapupAtMs > 0 && nowMs >= cfg.wrapupAtMs + cfg.hardWrapMs;
    const turnsHard = cfg.maxTurns > 0 && turnCount > cfg.maxTurns;
    return timeHard || turnsHard;
  }

  function isPreWrap(nowMs: number): boolean {
    if (isSoftWrap(nowMs)) {
      return false;
    }
    const nearTime = cfg.wrapupAtMs > 0 && warnBeforeMs > 0 && nowMs >= cfg.wrapupAtMs - warnBeforeMs;
    const nearTurns = cfg.maxTurns > 1 && turnCount === cfg.maxTurns - 1;
    return nearTime || nearTurns;
  }

  function buildWrapReason(): string {
    if (stallDetected) {
      const tried = attemptedSigs.length > 0 ? ` Attempted: ${attemptedSigs.join(" -> ")}.` : "";
      const errPart = lastErrorExcerpt ? ` Last error: ${lastErrorExcerpt}.` : "";
      return (
        `[STALL_DETECTED: ESCALATE_TO_BRAIN] ${stallReason}.${errPart}${tried} ` +
        "Tools are now disabled — stop retrying and immediately emit `[STALL_DETECTED: ESCALATE_TO_BRAIN]` " +
        "with the exact repeated error and attempted steps so Brain can take over."
      );
    }
    let reason =
      "WRAP_UP_NOW: Time/turn budget reached. Tools are now disabled — do NOT call any more tools. " +
      "Immediately write your final concise report now from the evidence already gathered.";
    if (cfg.briefMaxChars > 0) {
      reason += ` Target <= ${cfg.briefMaxChars} chars, no preamble.`;
    }
    return reason;
  }

  function activateHardWrap(): void {
    if (hardWrapActivated) {
      return;
    }
    hardWrapActivated = true;
    if (actions?.setActiveTools) {
      try {
        actions.setActiveTools([]);
      } catch {
        // Best-effort on runtimes without setActiveTools support.
      }
    }
    setThinkingWithFallback(actions, ["off", "minimal"]);
  }

  function activateStallWrap(reason: string): void {
    if (stallDetected) {
      return;
    }
    stallDetected = true;
    stallReason = reason;
    activateHardWrap();
  }

  let preWrapThinkingDropped = false;

  function activateExecSoftWrap(): void {
    if (execSoftWrapActivated || hardWrapActivated) {
      return;
    }
    execSoftWrapActivated = true;
    if (actions?.getActiveTools && actions?.setActiveTools) {
      try {
        const remaining = actions.getActiveTools().filter((t) => !EXPLORATION_TOOLS.has(t));
        actions.setActiveTools(remaining);
      } catch {
        // Fall back to onToolCall blocking of exploration tools.
      }
    }
    setThinkingWithFallback(actions, ["low", "minimal"]);
  }

  function syncPhase(nowMs: number): void {
    if (isHardWrap(nowMs)) {
      activateHardWrap();
    } else if (cfg.mode === "exec" && isSoftWrap(nowMs)) {
      activateExecSoftWrap();
    } else if (isPreWrap(nowMs) && !preWrapThinkingDropped) {
      // Proactively dial down thinking before the final wrap-up turn so
      // slow-thinking models don't exhaust the timeout mid-thought (#150).
      preWrapThinkingDropped = true;
      setThinkingWithFallback(actions, ["low", "minimal"]);
    }
  }

  return {
    getState() {
      return {
        turnCount,
        hardWrapActivated,
        execSoftWrapActivated,
        preWrapWarned,
        toolWrapNotified,
        contextWrapInjected,
        stallDetected,
        stallReason,
        repeatFailCount,
        repeatCallCount,
      };
    },
    onTurnStart(nowMs: number = Date.now()) {
      turnCount += 1;
      syncPhase(nowMs);
    },
    onTurnEnd(nowMs: number = Date.now()) {
      syncPhase(nowMs);
    },
    onToolResult(event: any, nowMs: number = Date.now()) {
      // Track consecutive identical tool+error failures for in-run stall detection (#108).
      if (event && !stallDetected && stallRepeatFailThreshold > 0) {
        const resText = extractResultText(event);
        const toolName = String(event?.toolName || lastCallSig.split(":", 1)[0] || "tool").toLowerCase();
        if (isToolResultFailure(event, resText, toolName)) {
          const normErr = normalizeStallError(resText || "tool_error");
          const failSig = `${toolName}|${normErr}`;
          lastErrorExcerpt = (resText || "tool error").replace(/\s+/g, " ").trim().slice(0, 180);
          if (failSig === lastFailSig) {
            repeatFailCount += 1;
          } else {
            lastFailSig = failSig;
            repeatFailCount = 1;
          }
          if (repeatFailCount >= stallRepeatFailThreshold) {
            activateStallWrap(
              `Repeated tool failure (${repeatFailCount} consecutive identical '${toolName}' errors)`
            );
          }
        } else {
          // Any successful tool execution resets consecutive failure count (progress made).
          repeatFailCount = 0;
          lastFailSig = "";
        }
      }
      syncPhase(nowMs);
      if (!event || event.structuredContent !== undefined || !Array.isArray(event.content)) {
        return undefined;
      }
      if (isHardWrap(nowMs)) {
        if (!toolWrapNotified) {
          toolWrapNotified = true;
          const wrapText = stallDetected ? `\n\n${buildWrapReason()}` : `\n\n[${buildWrapReason()}]`;
          return {
            content: [...event.content, { type: "text", text: wrapText }],
          };
        }
        return undefined;
      }
      if (isPreWrap(nowMs) && !preWrapWarned) {
        preWrapWarned = true;
        return {
          content: [
            ...event.content,
            {
              type: "text",
              text: "\n\n[WRAP_UP_SOON: Final exploration window — stop broad searching, keep reasoning minimal, and prepare your concise final report now; tools will be disabled on wrap-up.]",
            },
          ],
        };
      }
      return undefined;
    },
    onContext(event: any, nowMs: number = Date.now()) {
      syncPhase(nowMs);
      if (!isHardWrap(nowMs) || contextWrapInjected) {
        return undefined;
      }
      if (!event || !Array.isArray(event.messages)) {
        return undefined;
      }
      const last = event.messages.length > 0 ? event.messages[event.messages.length - 1] : null;
      if (last && last.role === "user") {
        return undefined;
      }
      contextWrapInjected = true;
      return {
        messages: [
          ...event.messages,
          {
            role: "user",
            content: `[FINAL_REPORT_REQUIRED] ${buildWrapReason()}`,
            timestamp: nowMs,
          },
        ],
      };
    },
    onToolCall(event: any, nowMs: number = Date.now()): { block: true; reason: string } | undefined {
      const toolName = String(event?.toolName || "");
      const input = (event?.input || {}) as Record<string, unknown>;

      // 1. Wrap-up Gate (deterministic hard phase transition: strip tools + drop thinking)
      if (isHardWrap(nowMs)) {
        activateHardWrap();
        toolWrapNotified = true;
        return { block: true, reason: buildWrapReason() };
      }
      if (cfg.mode === "exec" && isSoftWrap(nowMs)) {
        activateExecSoftWrap();
        if (EXPLORATION_TOOLS.has(toolName)) {
          return { block: true, reason: buildWrapReason() };
        }
      }

      // 2. Universal sensitive-path protection on reads & bash across ALL modes
      if (PATH_TOOLS.has(toolName)) {
        for (const rawP of extractCandidatePaths(input)) {
          if (rawP.startsWith("*")) continue;
          if (isSensitivePath(rawP) || isSensitivePath(resolveAgainstCwd(rawP, cfg.cwd))) {
            return {
              block: true,
              reason: `SENSITIVE_BLOCKED: '${rawP}' matches a blocked credential/secret path.`,
            };
          }
        }
      }

      // 3. Read-only mode guardrails (block write tools, path sandbox + read-only bash)
      if (cfg.mode === "research" || cfg.mode === "fast") {
        if (WRITE_TOOLS.has(toolName)) {
          return {
            block: true,
            reason: `READ_ONLY_BLOCKED: Write tool '${toolName}' is forbidden in ${cfg.mode} mode.`,
          };
        }
        if (PATH_TOOLS.has(toolName)) {
          for (const rawP of extractCandidatePaths(input)) {
            if (rawP.startsWith("*")) continue;
            const err = checkPathAllowed(rawP, cfg.cwd, cfg.allowedPaths);
            if (err) {
              return { block: true, reason: err };
            }
          }
        }
        if (toolName === "bash" && typeof input.command === "string") {
          const mut = isMutatingBash(input.command);
          if (mut) {
            return {
              block: true,
              reason: `READ_ONLY_BLOCKED: Mutating shell command (${mut}) is forbidden in ${cfg.mode} mode. Use read-only commands only.`,
            };
          }
          const scopeErr = checkBashScope(input.command, cfg.allowedPaths);
          if (scopeErr) {
            return {
              block: true,
              reason: `SCOPE_BLOCKED: ${scopeErr}. Stay strictly within cwd (${cfg.cwd}) or listed priority files.`,
            };
          }
        }
      }

      // 4. Scoped-write (`exec`) runtime enforcement: confine writes to cwd + declared writeScope
      if (cfg.mode === "exec") {
        if (WRITE_TOOLS.has(toolName)) {
          for (const rawP of extractCandidatePaths(input)) {
            const err = checkWriteScopeAllowed(rawP, cfg.cwd, cfg.writeScope);
            if (err) {
              return { block: true, reason: err };
            }
          }
        }
        if (toolName === "bash" && typeof input.command === "string") {
          const normCmd = input.command.replace(/\\/g, "/");
          for (const [re, label] of BASH_SENSITIVE_PATTERNS) {
            if (re.test(normCmd)) {
              return {
                block: true,
                reason: `SENSITIVE_BLOCKED: bash references sensitive ${label}.`,
              };
            }
          }
        }
      }

      // 5. In-run zero-progress repeated-call loop detection (#108).
      // Never triggers on a single slow command; only triggers on M consecutive identical calls.
      const callSig = buildToolCallSignature(toolName, input);
      recordAttempt(callSig);
      if (!stallDetected && stallZeroProgressThreshold > 0 && callSig) {
        if (callSig === lastCallSig && !WRITE_TOOLS.has(toolName)) {
          repeatCallCount += 1;
          if (repeatCallCount >= stallZeroProgressThreshold) {
            activateStallWrap(
              `Zero-progress loop (${repeatCallCount} consecutive identical calls to '${callSig}')`
            );
            toolWrapNotified = true;
            return { block: true, reason: buildWrapReason() };
          }
        } else {
          lastCallSig = callSig;
          repeatCallCount = 1;
        }
      }

      return undefined;
    },
  };
}

export default function piDelegateGuard(pi: any) {
  const mode = (process.env.PI_GUARD_MODE || "research").toLowerCase();
  const guardCwd = safeRealpath(process.env.PI_GUARD_CWD || process.cwd());
  const rawHardWrap = Number(process.env.PI_GUARD_HARD_WRAP_MS);
  const rawBriefMax = Number(process.env.PI_GUARD_BRIEF_MAX_CHARS);
  const rawWarnBefore = Number(process.env.PI_GUARD_WARN_BEFORE_MS);
  const rawStallFail = process.env.AO_STALL_REPEAT_FAIL_THRESHOLD;
  const rawStallLoop = process.env.AO_STALL_ZERO_PROGRESS_THRESHOLD;
  const stallRepeatFailThreshold =
    rawStallFail !== undefined && rawStallFail !== "" && Number.isFinite(Number(rawStallFail))
      ? Math.max(0, Math.floor(Number(rawStallFail)))
      : 3;
  const stallZeroProgressThreshold =
    rawStallLoop !== undefined && rawStallLoop !== "" && Number.isFinite(Number(rawStallLoop))
      ? Math.max(0, Math.floor(Number(rawStallLoop)))
      : 4;

  const actions: GuardRuntimeActions = {
    setActiveTools: typeof pi?.setActiveTools === "function" ? (names) => pi.setActiveTools(names) : undefined,
    setThinkingLevel: typeof pi?.setThinkingLevel === "function" ? (lvl) => pi.setThinkingLevel(lvl) : undefined,
    getActiveTools: typeof pi?.getActiveTools === "function" ? () => pi.getActiveTools() : undefined,
  };

  const handler = createGuardHandler(
    {
      mode,
      cwd: guardCwd,
      allowedPaths: parsePathList(process.env.PI_GUARD_ALLOWED_PATHS, guardCwd),
      writeScope: parsePathList(process.env.PI_GUARD_WRITE_SCOPE, guardCwd),
      wrapupAtMs: Number(process.env.PI_GUARD_WRAPUP_AT_MS || "0"),
      maxTurns: Number(process.env.PI_GUARD_MAX_TURNS || "0"),
      hardWrapMs: Number.isFinite(rawHardWrap) && rawHardWrap >= 0 ? rawHardWrap : 12000,
      briefMaxChars: Number.isFinite(rawBriefMax) && rawBriefMax > 0 ? Math.floor(rawBriefMax) : 0,
      warnBeforeMs: Number.isFinite(rawWarnBefore) && rawWarnBefore >= 0 ? rawWarnBefore : 12000,
      stallRepeatFailThreshold,
      stallZeroProgressThreshold,
    },
    actions,
  );

  pi.on("turn_start", () => {
    handler.onTurnStart();
  });

  pi.on("turn_end", () => {
    handler.onTurnEnd();
  });

  pi.on("tool_call", async (event: any) => handler.onToolCall(event));

  pi.on("tool_result", async (event: any) => handler.onToolResult(event));

  pi.on("context", async (event: any) => handler.onContext(event));
}
