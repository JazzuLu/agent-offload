#!/usr/bin/env bash
set -euo pipefail

# Zero-dependency installer for agent-offload (macOS / Linux / WSL).
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash -s -- --lang zh

REPO_URL="${AGENT_OFFLOAD_REPO_URL:-https://github.com/JazzuLu/agent-offload.git}"
INSTALL_DIR="${AGENT_OFFLOAD_HOME:-$HOME/.local/share/agent-offload}"
AO_LANG=""
NON_INTERACTIVE=0
SKIP_DOCTOR=0
DRY_RUN=0

usage() {
  cat <<'EOF'
agent-offload zero-dependency installer

Options:
  --dir <path>         Install directory (default: ~/.local/share/agent-offload)
  --lang <en|zh>       Output language for setup & doctor (default: auto from env, fallback en)
  --non-interactive    Run non-interactive `setup --write --smoke` instead of wizard
  --skip-doctor        Skip the final `offload.py doctor` check
  --dry-run            Print commands without executing them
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
    --dry-run)
      DRY_RUN=1
      shift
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

if [ "$SKIP_DOCTOR" -eq 0 ]; then
  run_cmd python3 "$OFFLOAD_PY" doctor --lang "$AO_LANG" || true
fi

if [ "$AO_LANG" = "zh" ]; then
  cat <<EOF

✅ agent-offload 已就绪: $INSTALL_DIR
下一步：
  1. 复制上方输出的 MCP Server / Hook 配置片段到你的宿主（Antigravity / Claude Code / Codex / Cursor）
  2. 重启宿主会话使 MCP 与护栏生效
  3. 需要可视化看省 Token、任务与审计时运行: python3 "$OFFLOAD_PY" ui
EOF
else
  cat <<EOF

✅ agent-offload is ready at: $INSTALL_DIR
Next steps:
  1. Paste the printed MCP Server / Hook snippet into your host (Antigravity / Claude Code / Codex / Cursor)
  2. Restart/reload your host session so MCP tools and guardrails take effect
  3. Launch the local dashboard anytime with: python3 "$OFFLOAD_PY" ui
EOF
fi
