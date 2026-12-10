/**
 * Zero-dependency Pi runtime guard extension for agent-offload (v1.2).
 *
 * Enforces deterministic boundaries that prompts alone cannot guarantee:
 * 1. Wrap-up Gate: blocks further exploration tools once the soft time/turn
 *    budget expires so the worker emits its final report instead of getting
 *    SIGKILLed with zero output after burning 150k tokens.
 * 2. Path Sandbox (research/fast): blocks crawling outside cwd/allowed files
 *    or into node_modules / .git / system & Pi install directories.
 * 3. True Read-Only Bash (research/fast): blocks mutating shell commands.
 */

import fs from "node:fs";
import path from "node:path";

const GUARD_MODE = (process.env.PI_GUARD_MODE || "research").toLowerCase();
const RAW_CWD = process.env.PI_GUARD_CWD || process.cwd();
const WRAPUP_AT_MS = Number(process.env.PI_GUARD_WRAPUP_AT_MS || "0");
const MAX_TURNS = Number(process.env.PI_GUARD_MAX_TURNS || "0");
const _rawHardWrap = Number(process.env.PI_GUARD_HARD_WRAP_MS);
const HARD_WRAP_MS = Number.isFinite(_rawHardWrap) && _rawHardWrap >= 0 ? _rawHardWrap : 12000;
const _rawBriefMax = Number(process.env.PI_GUARD_BRIEF_MAX_CHARS);
const BRIEF_MAX_CHARS = Number.isFinite(_rawBriefMax) && _rawBriefMax > 0 ? Math.floor(_rawBriefMax) : 0;

function safeRealpath(p: string): string {
  try {
    return fs.realpathSync(p);
  } catch {
    return path.resolve(p);
  }
}

const GUARD_CWD = safeRealpath(RAW_CWD);

let ALLOWED_PATHS: string[] = [];
try {
  const parsed = JSON.parse(process.env.PI_GUARD_ALLOWED_PATHS || "[]");
  if (Array.isArray(parsed)) {
    ALLOWED_PATHS = parsed.filter((x) => typeof x === "string" && x.length > 0).map(safeRealpath);
  }
} catch {
  ALLOWED_PATHS = [];
}

const FORBIDDEN_SEGMENTS = [
  "/node_modules/",
  "/.git/",
  "/opt/homebrew/",
  "/.pi/agent/install/",
  "/usr/local/cellar/",
  "/library/frameworks/",
];

const PATH_TOOLS = new Set(["read", "find", "grep", "ls", "fffind", "ffgrep"]);
const EXPLORATION_TOOLS = new Set(["read", "find", "grep", "ls", "fffind", "ffgrep", "web_search", "fetch_url"]);

function isUnder(target: string, root: string): boolean {
  const rel = path.relative(root, target);
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

function isExplicitlyAllowed(target: string): boolean {
  for (const allowed of ALLOWED_PATHS) {
    if (target === allowed || isUnder(target, allowed)) {
      return true;
    }
  }
  return false;
}

function checkPathAllowed(rawPath: string): string | null {
  const resolved = safeRealpath(path.isAbsolute(rawPath) ? rawPath : path.resolve(GUARD_CWD, rawPath));
  if (isExplicitlyAllowed(resolved)) {
    return null;
  }
  const lower = (resolved + "/").toLowerCase();
  for (const seg of FORBIDDEN_SEGMENTS) {
    if (lower.includes(seg)) {
      return `SCOPE_BLOCKED: '${rawPath}' enters forbidden dependency/system path (${seg.trim()}). Stay strictly within scoped repo files.`;
    }
  }
  if (!isUnder(resolved, GUARD_CWD)) {
    return `SCOPE_BLOCKED: '${rawPath}' is outside cwd (${GUARD_CWD}). Only inspect files inside cwd or explicitly listed priority files.`;
  }
  return null;
}

function isMutatingBash(cmd: string): string | null {
  // Strip benign stderr redirections like `2>/dev/null` or `2>&1` before checking `>`
  const cleaned = cmd.replace(/\b2\s*>\s*(&1|\/dev\/null)\b/g, "");
  if (/(?:^|[^0-9&])>>?/.test(cleaned) || /\|\s*tee\b/.test(cleaned)) {
    return "output redirection / tee";
  }
  const patterns: Array<[RegExp, string]> = [
    [/(?:^|[;&|(\n])\s*(?:rm|rmdir|mv|cp|chmod|chown|mkdir|touch|truncate|dd|ln|install)\b/, "filesystem mutation"],
    [/\b(?:sh|bash|zsh)\s+-c\b/, "nested shell wrapper"],
    [/\bsed\s+[^\n]*-i\b|\bperl\s+[^\n]*-i\b/, "in-place file edit"],
    [/\bgit\s+(?:add|commit|push|pull|fetch|reset|checkout|switch|clean|merge|rebase|cherry-pick|stash|tag|rm|mv|branch\s+-[dDmM])\b/, "mutating git command"],
    [/\b(?:npm|pnpm|yarn|pip|pip3|brew)\s+(?:install|uninstall|remove|upgrade|update|publish)\b/, "package mutation"],
    [/\bfind\b[^\n]*(?:-delete|-exec|-execdir|-ok)\b/, "mutating find action"],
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

function checkBashScope(cmd: string): string | null {
  const lower = cmd.toLowerCase();
  const blockedPrefixes = ["/etc/", "/opt/homebrew/", "/.pi/agent/install/", "/usr/local/cellar/", "/node_modules/"];
  for (const seg of blockedPrefixes) {
    if (lower.includes(seg)) {
      // Allow if explicitly whitelisted in ALLOWED_PATHS
      const allowed = ALLOWED_PATHS.some((a) => a.toLowerCase().includes(seg.slice(0, -1)));
      if (!allowed) {
        return `bash references forbidden/out-of-scope path (${seg})`;
      }
    }
  }
  return null;
}

export default function piDelegateGuard(pi: any) {
  let turnCount = 0;

  pi.on("turn_start", () => {
    turnCount += 1;
  });

  pi.on("tool_call", async (event: any) => {
    const toolName = String(event?.toolName || "");
    const input = (event?.input || {}) as Record<string, unknown>;
    const now = Date.now();

    // 1. Wrap-up Gate (deterministic soft deadline / turn cap)
    const timeExpired = WRAPUP_AT_MS > 0 && now >= WRAPUP_AT_MS;
    const turnsExpired = MAX_TURNS > 0 && turnCount >= MAX_TURNS;

    if (timeExpired || turnsExpired) {
      const hardExecWrap =
        (WRAPUP_AT_MS > 0 && now >= WRAPUP_AT_MS + HARD_WRAP_MS) ||
        (MAX_TURNS > 0 && turnCount > MAX_TURNS);
      if (GUARD_MODE !== "exec" || EXPLORATION_TOOLS.has(toolName) || hardExecWrap) {
        let reason =
          "WRAP_UP_NOW: Time/turn budget nearly exhausted. Do NOT call any more tools. " +
          "Immediately write your final concise report now from the evidence already gathered.";
        if (BRIEF_MAX_CHARS > 0) {
          reason += ` Target <= ${BRIEF_MAX_CHARS} chars, no preamble.`;
        }
        return {
          block: true,
          reason,
        };
      }
    }

    // 2. Read-only mode guardrails (path sandbox + read-only bash)
    if (GUARD_MODE === "research" || GUARD_MODE === "fast") {
      if (PATH_TOOLS.has(toolName)) {
        const candidates: string[] = [];
        for (const key of ["path", "file_path", "dir", "directory", "cwd"]) {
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
        for (const rawP of candidates) {
          // Ignore glob-only patterns without path separators or wildcards at start
          if (rawP.startsWith("*")) continue;
          const err = checkPathAllowed(rawP);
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
            reason: `READ_ONLY_BLOCKED: Mutating shell command (${mut}) is forbidden in ${GUARD_MODE} mode. Use read-only commands only.`,
          };
        }
        const scopeErr = checkBashScope(input.command);
        if (scopeErr) {
          return {
            block: true,
            reason: `SCOPE_BLOCKED: ${scopeErr}. Stay strictly within cwd (${GUARD_CWD}) or listed priority files.`,
          };
        }
      }
    }
  });
}
