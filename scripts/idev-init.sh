#!/usr/bin/env bash
# idev-init: bootstrap a fresh machine from zero to a working conductor.
#
#   bash scripts/idev-init.sh                          # install from THIS checkout
#   bash scripts/idev-init.sh --repo <URL> --dest DIR  # clone first, then install
#
# init is the guided front door install-idev.sh never had: clone guidance,
# dependency AUTO-INSTALL (install-deps.sh owns the one copy of that logic),
# a binary build when a Go toolchain exists, companion-skill provenance
# hints when the true sources are missing, then the existing one-shot
# installer untouched.
# Re-running is safe: every step below is idempotent or delegates to one
# that is.
#
# Exit: 0 installed (possibly with MISS notes), 1 usage/clone failure.
set -uo pipefail

ROOT=""
REPO=""
DEST=""

while [ $# -gt 0 ]; do
  case "$1" in
    --repo) REPO="${2:-}"; shift 2 ;;
    --repo=*) REPO="${1#--repo=}"; shift ;;
    --dest) DEST="${2:-}"; shift 2 ;;
    --dest=*) DEST="${1#--dest=}"; shift ;;
    -h|--help)
      sed -n '2,12p' "$0" 2>/dev/null || true
      exit 0 ;;
    *)
      echo "FAIL unexpected arg $1 (usage: idev-init.sh [--repo <URL>] [--dest <DIR>])" >&2
      exit 1 ;;
  esac
done

echo "# idev init"

# --- locate or clone the checkout ------------------------------------------
if [ -n "$REPO" ]; then
  if [ -z "$DEST" ]; then
    echo "FAIL --dest is required with --repo (no default checkout path is guessed)" >&2
    echo "HINT: bash scripts/idev-init.sh --repo <URL> --dest ~/go/src/github.com/idev" >&2
    exit 1
  fi
  if [ -e "$DEST" ] && [ ! -d "$DEST/.git" ]; then
    echo "FAIL $DEST exists and is not a git checkout" >&2
    exit 1
  fi
  if [ ! -d "$DEST/.git" ]; then
    echo "## clone"
    git clone --depth 1 "$REPO" "$DEST" || { echo "FAIL clone $REPO" >&2; exit 1; }
  else
    echo "OK   checkout exists at $DEST (clone skipped)"
  fi
  ROOT="$(cd "$DEST" && pwd -P)"
else
  ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
  [ -f "$ROOT/SKILL.md" ] || { echo "FAIL not a checkout: $ROOT (pass --repo/--dest to clone)" >&2; exit 1; }
  echo "OK   checkout $ROOT"
fi

# --- dependencies: report, then AUTO-INSTALL via install-deps.sh ------------
# 2026-12-20 人定案「提供一键安装能力（自动下载装配所有依赖）」推翻了
# 「只报不装」的旧职权。install-deps.sh 是唯一一处依赖安装逻辑（一数一主）：
# 有安全通道的自动装（pip user site / brew userland / codegraph 官方
# self-contained 装配器 / 有上游的 companion clone+symlink），无通道的
# （python3 本体、FTS5、本地手工产物 grilling）只报 MISS+指引，不伪造。
# 先 --check 给人看全貌，再真装——init 是引导，人该看到将要装什么。
bash "${ROOT}/scripts/install-deps.sh" --check
echo "## auto-install dependencies"
bash "${ROOT}/scripts/install-deps.sh"

# --- binaries ----------------------------------------------------------------
# bin/ is gitignored by design; a fresh checkout has none. Build when a Go
# toolchain exists; without one the python lane still runs (IDEV_ENGINE=python,
# README「构建」节), and idev_bin.py rebuilds lazily later if Go arrives.
# ideva/idevd are pure Go additions — they fail independently of idev.
if command -v go >/dev/null 2>&1; then
  echo "## build bin/idev"
  if (cd "$ROOT" && go build -o bin/idev ./cmd/idev); then
    echo "OK   $ROOT/bin/idev"
  else
    echo "MISS go build failed — the python lane still works (IDEV_ENGINE=python)" >&2
  fi
  echo "## build bin/ideva bin/idevd"
  if (cd "$ROOT" && go build -o bin/ideva ./cmd/ideva && go build -o bin/idevd ./cmd/idevd); then
    echo "OK   $ROOT/bin/ideva $ROOT/bin/idevd"
  else
    echo "MISS agent CLI build failed — bin/idev above is unaffected" >&2
  fi
else
  echo "MISS go toolchain — run with IDEV_ENGINE=python, or install Go and re-run" >&2
fi

# --- companion-skill provenance --------------------------------------------
# install-deps.sh 已处理有上游的 companion（clone+symlink）与本地手工产物
# （grilling，报 HINT 不伪造）。这里只补它不管的：可选同伴的上游提示。
# 真源已到位的由 install-deps.sh 报 OK，不重复。
for name in grilling setup-agents-docs; do
  if [ -e "${HOME}/.cursor/skills/${name}/SKILL.md" ] || { [ -L "${HOME}/.cursor/skills/${name}" ] && [ -e "${HOME}/.cursor/skills/${name}" ]; }; then
    echo "OK   companion skill ${name}"
  else
    echo "MISS companion skill ${name} — true source must live at ~/.cursor/skills/${name}" >&2
    echo "HINT 内网仓：git clone <上游> 后 ln -s 到 ~/.cursor/skills/${name}；无上游的（grilling）为本地手工产物，从既有机器拷真源" >&2
  fi
done

# Optional companions: report only, never block.
for opt_name in understand-anything super-linter show-me; do
  if [ -e "${HOME}/.cursor/skills/${opt_name}/SKILL.md" ] || { [ -L "${HOME}/.cursor/skills/${opt_name}" ] && [ -e "${HOME}/.cursor/skills/${opt_name}" ]; }; then
    echo "OK   optional companion ${opt_name}"
  else
    echo "HINT optional companion ${opt_name} missing (not required; put its true source at ~/.cursor/skills/${opt_name} to enable)" >&2
  fi
done

# --- install (the existing one-shot, untouched) ----------------------------
echo "## install"
if ! bash "${ROOT}/scripts/install-idev.sh"; then
  echo "FAIL install-idev reported a failure; fix the step above and re-run" >&2
  exit 1
fi

echo
echo "## next"
echo "  1. 重启宿主会话（Claude Code / Cursor 只在会话启动时读 agents 与 skills）"
echo "  2. 新会话里说一条交付诉求，或直接 /idev —— 五个执行者（idev-coder 等）已挂载为子 agent"
echo "  3. 以后升级：bash scripts/idev-update.sh"
exit 0
