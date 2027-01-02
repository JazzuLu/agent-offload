#!/usr/bin/env bash
set -euo pipefail

# Zero-dependency installer for agent-offload (macOS / Linux / WSL).
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash -s -- --lang zh

REPO_URL="${AGENT_OFFLOAD_REPO_URL:-https://github.com/JazzuLu/agent-offload.git}"
INSTALL_DIR="${AGENT_OFFLOAD_HOME:-$HOME/.local/share/agent-offload}"
AO_LANG=""
AO_MODE="cli"
NON_INTERACTIVE=0
SKIP_DOCTOR=0
NO_DEFAULT_PLUGINS=0
DRY_RUN=0
DO_UNINSTALL=0
DO_PURGE=0
ASSUME_YES=0
UNINSTALL_HOSTS=()

usage() {
  cat <<'EOF'
agent-offload zero-dependency installer / uninstaller

Options:
  --dir <path>         Install directory (default: ~/.local/share/agent-offload)
  --mode <cli|mcp>     Install mode: 'cli' (CLI-First, 0 MCP schema tokens, default) or 'mcp' (optional MCP server)
  --lang <en|zh>       Output language for setup & doctor (default: auto from env, fallback en)
  --non-interactive    Run non-interactive `setup --write --smoke` instead of wizard
  --skip-doctor        Skip the final `offload.py doctor` check
  --no-default-plugins Skip installing default-optional plugins (e.g. official/model-fingerprint)
  --uninstall          Safely uninstall agent-offload hooks, native subagents, and managed install
  --purge              With --uninstall, also remove ~/.config/agent-offload and ~/.local/state/agent-offload
  --host <host>        With --uninstall, limit cleanup to a specific host (repeatable)
  --yes, -y            With --uninstall, skip confirmation prompt
  --dry-run            Print planned commands/removals without executing them
  -h, --help           Show this help message
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --dir)
      if [ "$#" -lt 2 ]; then
        echo "Error: --dir requires a path argument" >&2
        exit 2
      fi
      INSTALL_DIR="$2"
      shift 2
      ;;
    --mode)
      if [ "$#" -lt 2 ]; then
        echo "Error: --mode requires 'cli' or 'mcp'" >&2
        exit 2
      fi
      case "$2" in
        cli|mcp) AO_MODE="$2" ;;
        *)
          echo "Error: --mode must be 'cli' or 'mcp' (got: $2)" >&2
          exit 2
          ;;
      esac
      shift 2
      ;;
    --lang)
      if [ "$#" -lt 2 ]; then
        echo "Error: --lang requires 'en' or 'zh'" >&2
        exit 2
      fi
      AO_LANG="$2"
      shift 2
      ;;
    --non-interactive)
      NON_INTERACTIVE=1
      shift
      ;;
    --skip-doctor)
      SKIP_DOCTOR=1
      shift
      ;;
    --no-default-plugins)
      NO_DEFAULT_PLUGINS=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --uninstall)
      DO_UNINSTALL=1
      shift
      ;;
    --purge)
      DO_PURGE=1
      shift
      ;;
    --yes|-y)
      ASSUME_YES=1
      shift
      ;;
    --host)
      if [ "$#" -lt 2 ]; then
        echo "Error: --host requires a host name" >&2
        exit 2
      fi
      UNINSTALL_HOSTS+=("$2")
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

detect_lang() {
  local raw="${AO_LANG:-${AGENT_OFFLOAD_LANG:-${LC_ALL:-${LANG:-en}}}}"
  raw="$(printf '%s' "$raw" | tr '[:upper:]' '[:lower:]')"
  case "$raw" in
    zh*) printf 'zh' ;;
    *) printf 'en' ;;
  esac
}

AO_LANG="$(detect_lang)"

if [ "$DO_UNINSTALL" -eq 1 ]; then
  UNINSTALL_OFFLOAD="$INSTALL_DIR/scripts/offload.py"
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
  if [ ! -f "$UNINSTALL_OFFLOAD" ] && [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/offload.py" ]; then
    UNINSTALL_OFFLOAD="$SCRIPT_DIR/offload.py"
  fi
  if command -v python3 >/dev/null 2>&1 && [ -f "$UNINSTALL_OFFLOAD" ]; then
    UN_ARGS=(uninstall --install-dir "$INSTALL_DIR" --lang "$AO_LANG")
    [ "$DRY_RUN" -eq 1 ] && UN_ARGS+=(--dry-run)
    [ "$DO_PURGE" -eq 1 ] && UN_ARGS+=(--purge)
    [ "$ASSUME_YES" -eq 1 ] && UN_ARGS+=(--yes)
    for h in "${UNINSTALL_HOSTS[@]:-}"; do
      [ -n "$h" ] && UN_ARGS+=(--host "$h")
    done
    exec python3 "$UNINSTALL_OFFLOAD" "${UN_ARGS[@]}"
  fi
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[dry-run] offload.py not found under $INSTALL_DIR; would remove managed install dir if present."
    exit 0
  fi
  echo "agent-offload CLI not found at $UNINSTALL_OFFLOAD; nothing further to uninstall." >&2
  exit 0
fi

run_cmd() {
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '[dry-run]'
    for arg in "$@"; do
      printf ' %q' "$arg"
    done
    printf '\n'
  else
    "$@"
  fi
}

check_prereqs() {
  if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 (>= 3.10) is required." >&2
    exit 1
  fi
  python3 -c 'import sys; assert sys.version_info >= (3, 10), f"Python 3.10+ required, found {sys.version.split()[0]}"'
  if ! command -v git >/dev/null 2>&1; then
    echo "Error: git is required to clone/update agent-offload." >&2
    exit 1
  fi
}

if [ "$DRY_RUN" -eq 0 ]; then
  check_prereqs
fi

if [ "$AO_LANG" = "zh" ]; then
  echo "==> 安装/更新 agent-offload 到: $INSTALL_DIR"
else
  echo "==> Installing/updating agent-offload into: $INSTALL_DIR"
fi

if [ -d "$INSTALL_DIR/.git" ]; then
  if [ "$DRY_RUN" -eq 1 ] || [ -z "$(git -C "$INSTALL_DIR" status --porcelain 2>/dev/null)" ]; then
    run_cmd git -C "$INSTALL_DIR" pull --ff-only
  else
    if [ "$AO_LANG" = "zh" ]; then
      echo "==> 检测到本地有未提交改动，跳过 git pull，直接使用现有目录。"
    else
      echo "==> Local uncommitted changes detected; skipping git pull and using existing checkout."
    fi
  fi
else
  run_cmd mkdir -p "$(dirname "$INSTALL_DIR")"
  run_cmd git clone "$REPO_URL" "$INSTALL_DIR"
fi

OFFLOAD_PY="$INSTALL_DIR/scripts/offload.py"

if [ "$NON_INTERACTIVE" -eq 1 ]; then
  run_cmd python3 "$OFFLOAD_PY" setup --write --smoke --lang "$AO_LANG"
else
  if [ "$DRY_RUN" -eq 1 ]; then
    run_cmd python3 "$OFFLOAD_PY" setup --interactive --write --smoke --lang "$AO_LANG"
  elif [ -t 0 ]; then
    run_cmd python3 "$OFFLOAD_PY" setup --interactive --write --smoke --lang "$AO_LANG"
  elif [ -r /dev/tty ]; then
    python3 "$OFFLOAD_PY" setup --interactive --write --smoke --lang "$AO_LANG" </dev/tty
  else
    run_cmd python3 "$OFFLOAD_PY" setup --write --smoke --lang "$AO_LANG"
  fi
fi

if [ "$NO_DEFAULT_PLUGINS" -eq 0 ]; then
  run_cmd python3 "$OFFLOAD_PY" plugin reconcile-defaults || true
fi

if [ "$SKIP_DOCTOR" -eq 0 ]; then
  run_cmd python3 "$OFFLOAD_PY" doctor --lang "$AO_LANG" || true
fi

if [ "$AO_MODE" = "cli" ]; then
  if [ "$AO_LANG" = "zh" ]; then
    cat <<EOF

✅ agent-offload 已就绪 (CLI-First 模式 · 0 MCP Schema 税): $INSTALL_DIR
下一步：
  1. 随时运行自描述入口查看已绑定便宜模型与场景:
     python3 "$OFFLOAD_PY" show --lang zh
  2. 将精简规则 ($INSTALL_DIR/rules/AGENTS.md，<=2,200 字符) 与按需 Skill ($INSTALL_DIR/skills/agent-offload/SKILL.md) 接入宿主；
     为免每次终端审批，可在宿主权限里放行前缀: python3 "$OFFLOAD_PY" *
  3. 长任务（可能超宿主 Shell 超时）请用异步模式:
     python3 "$OFFLOAD_PY" start -s research -p "..." -> status <id> -> result <id>
  4. 如需在桌面端/严审 Bash 宿主使用可选 MCP，重跑安装加 --mode mcp；可视化看板: python3 "$OFFLOAD_PY" ui
EOF
  else
    cat <<EOF

✅ agent-offload is ready (CLI-First mode · 0 MCP schema tokens): $INSTALL_DIR
Next steps:
  1. Inspect bound cheap workers, scenes, and exact CLI syntax anytime:
     python3 "$OFFLOAD_PY" show
  2. Link slim rules ($INSTALL_DIR/rules/AGENTS.md, <=2,200 chars) and on-demand Skill ($INSTALL_DIR/skills/agent-offload/SKILL.md) in your host;
     to avoid per-call Bash prompts, allowlist: python3 "$OFFLOAD_PY" *
  3. For long tasks exceeding host shell timeouts, use async dispatch:
     python3 "$OFFLOAD_PY" start -s research -p "..." -> status <id> -> result <id>
  4. Need optional MCP for desktop / strict-Bash hosts? Re-run with --mode mcp. Dashboard: python3 "$OFFLOAD_PY" ui
EOF
  fi
else
  if [ "$AO_LANG" = "zh" ]; then
    cat <<EOF

✅ agent-offload 已就绪 (Optional MCP 模式): $INSTALL_DIR
提示：仓库根目录已改为纯 CLI-First（不再自动拉起空闲 MCP 进程），MCP 需按需显式注册。
下一步：
  1. 复制上方输出的绝对路径 MCP Server / Hook 配置片段到你的宿主（Antigravity / Claude Code / Codex / Cursor）
     （或参考便携模板: $INSTALL_DIR/docs/templates/mcp_config.json）
  2. 重启宿主会话使 MCP 与护栏生效
  3. 随时运行 python3 "$OFFLOAD_PY" show --lang zh 查看概览，或运行 python3 "$OFFLOAD_PY" ui 打开看板
EOF
  else
    cat <<EOF

✅ agent-offload is ready (Optional MCP mode): $INSTALL_DIR
Note: the repo root is now pure CLI-First (0 auto-spawned idle MCP processes); MCP is explicit opt-in.
Next steps:
  1. Paste the printed absolute-path MCP Server / Hook snippet into your host (Antigravity / Claude Code / Codex / Cursor)
     (or use the portable reference template: $INSTALL_DIR/docs/templates/mcp_config.json)
  2. Restart/reload your host session so MCP tools and guardrails take effect
  3. Inspect runtime summary anytime with: python3 "$OFFLOAD_PY" show (dashboard: python3 "$OFFLOAD_PY" ui)
EOF
  fi
fi
