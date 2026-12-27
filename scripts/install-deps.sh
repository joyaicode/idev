#!/usr/bin/env bash
# idev external dependencies: detect + auto-install what has a safe channel.
#
#   bash scripts/install-deps.sh            # detect + auto-install (idempotent)
#   bash scripts/install-deps.sh --check    # report only, change nothing
#
# Authority note: until 2026-12 the install chain only DETECTED and REPORTED
# missing dependencies ("installing software is not this script's authority",
# proposal 20261117). The person overturned that on 2026-12-20:
# 「提供一键安装能力（自动下载装配所有依赖）」. What survived the overturn
# are the safety rails, not the refusal:
#   - never sudo; pip installs only into the user site
#   - never overwrite an existing file/directory (present = satisfied)
#   - every failure degrades to MISS + hint; the python lane keeps running
#   - items with no download channel (python3 itself, sqlite3 FTS5, the
#     locally-authored grilling skill, understand-anything / super-linter
#     wrappers whose SKILL.md does not exist upstream) are reported with a
#     provenance hint, not fabricated
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
MODE=install

while [ $# -gt 0 ]; do
  case "$1" in
    --check) MODE=check; shift ;;
    -h|--help)
      sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *) echo "unknown arg: $1" >&2; exit 1 ;;
  esac
done

echo "# idev install-deps (mode: ${MODE})"

# Cloned true sources live here (override with IDEV_DEPS_DIR). Each clone is
# the ONE copy; ~/.cursor/skills/<name> symlinks into it.
DEPS_DIR="${IDEV_DEPS_DIR:-${HOME}/.local/share/idev/deps}"

miss=0
warn=0

ok()   { echo "OK   $1"; }
miss_line() { echo "MISS $1 — $2" >&2; miss=$((miss+1)); }
hint_line() { echo "HINT $1" >&2; warn=$((warn+1)); }

report_only() { [ "${MODE}" = "check" ]; }

# ---------------------------------------------------------------------------
# python3 — no channel. macOS ships /usr/bin/python3; a machine without it
# needs the person (brew install python / xcode-select --install). Fabricating
# an install here would mean sudo, which this script never does.
if command -v python3 >/dev/null 2>&1; then
  ok "python3 ($(python3 --version 2>&1))"
else
  miss_line "python3" "brew install python (or xcode-select --install); 本脚本不 sudo"
fi

# ---------------------------------------------------------------------------
# PyYAML + jsonschema (requirements.txt is the one dependency list — no second
# copy here). User site only; PEP 668 (homebrew externally-managed) gets the
# flag requirements.txt documents. Missing jsonschema degrades one check;
# missing pyyaml blocks every yaml lock, so try hard before giving up.
if python3 -c "import yaml, jsonschema" >/dev/null 2>&1; then
  ok "python deps (PyYAML, jsonschema)"
elif report_only; then
  miss_line "python deps" "python3 -m pip install --user -r requirements.txt"
else
  echo "## python3 -m pip install --user -r requirements.txt"
  if python3 -m pip install --user -r "${ROOT}/requirements.txt" >/dev/null 2>&1 \
     || python3 -m pip install --user --break-system-packages -r "${ROOT}/requirements.txt" >/dev/null 2>&1; then
    ok "python deps installed (user site)"
  else
    miss_line "python deps" "python3 -m pip install --user [--break-system-packages] -r requirements.txt"
  fi
fi

# ---------------------------------------------------------------------------
# sqlite3 FTS5 — no channel. It is part of the python build, not a package;
# a python without it needs a different python, not an install step.
if python3 -c "import sqlite3; c=sqlite3.connect(':memory:'); c.execute(\"CREATE VIRTUAL TABLE t USING fts5(x)\")" >/dev/null 2>&1; then
  ok "sqlite3 FTS5 (stdlib)"
else
  miss_line "sqlite3 FTS5" "随 python3 构建，不单独安装；换一个带 FTS5 的 python3（brew 的默认带）"
fi

# ---------------------------------------------------------------------------
# go toolchain — needed only to build bin/idev; python lane runs without it.
# brew is userland (no sudo). Without brew on Linux we print the apt line
# rather than run it (apt needs sudo).
if command -v go >/dev/null 2>&1; then
  ok "go toolchain ($(go version 2>/dev/null | awk '{print $3}'))"
elif report_only; then
  miss_line "go toolchain" "only needed to rebuild bin/idev; python lane runs without"
elif command -v brew >/dev/null 2>&1; then
  echo "## brew install go"
  if brew install go >/dev/null 2>&1; then
    ok "go toolchain installed (brew)"
  else
    miss_line "go toolchain" "brew install go 失败；可先用 IDEV_ENGINE=python 跑"
  fi
elif command -v apt-get >/dev/null 2>&1; then
  hint_line "go: 无 brew；sudo apt-get install golang-go 需要人执行（本脚本不 sudo）"
  miss_line "go toolchain" "或从 https://go.dev/dl/ 下载安装到 userland"
else
  hint_line "go: 从 https://go.dev/dl/ 下载安装（无 brew / apt 通道）"
  miss_line "go toolchain" "only needed to rebuild bin/idev; python lane runs without"
fi

# ---------------------------------------------------------------------------
# codegraph CLI — official installer, self-contained (bundles its own node,
# writes only ~/.codegraph + ~/.local/bin). Optional: idev skips graph
# features when absent.
if command -v codegraph >/dev/null 2>&1; then
  ok "codegraph CLI ($(codegraph --version 2>/dev/null | head -1))"
elif report_only; then
  miss_line "codegraph CLI" "optional; idev skips graph features when absent"
else
  echo "## curl -fsSL codegraph install.sh | sh"
  if curl -fsSL https://raw.githubusercontent.com/colbymchenry/codegraph/main/install.sh | sh >/dev/null 2>&1; then
    ok "codegraph CLI installed (official bundle)"
  else
    miss_line "codegraph CLI" "curl https://raw.githubusercontent.com/colbymchenry/codegraph/main/install.sh | sh 手跑；或 npm i -g @colbymchenry/codegraph（可选依赖，缺了不挡）"
  fi
fi

# ---------------------------------------------------------------------------
# Node.js LTS — pdd-kit 的前置（它自带 node 除外；codegraph 自捆 node 不用）。
# 走 brew（userland，无 sudo），照 go toolchain 那段。Optional：只影响 pdd-kit。
if command -v node >/dev/null 2>&1; then
  ok "node ($(node --version 2>/dev/null))"
elif report_only; then
  miss_line "node" "optional; pdd-kit（prove mode）需要 LTS"
elif command -v brew >/dev/null 2>&1; then
  echo "## brew install node"
  if brew install node >/dev/null 2>&1; then
    ok "node installed (brew)"
  else
    miss_line "node" "brew install node 失败；pdd-kit 的 prove mode 需要它（可选，缺了不挡）"
  fi
else
  hint_line "node: 无 brew 通道；pdd-kit（可选）自带说明见其 install 文档"
  miss_line "node" "optional; prove mode 需要时手装 LTS"
fi

# ---------------------------------------------------------------------------
# pdd-kit CLI (githubnext/pdd-kit, MIT) — proof-driven development, verify
# prove mode 的证明后端调度器（Go→gobra）。研究原型，不锁版本；缺了 prove mode
# 整体降级为普通红绿用例（UNPROVEN(后端缺失)），不挡其它 lane。
if command -v pdd-kit >/dev/null 2>&1; then
  ok "pdd-kit ($(pdd-kit --version 2>/dev/null | head -1))"
elif report_only; then
  miss_line "pdd-kit" "optional; prove mode 降级为普通红绿用例"
else
  echo "## curl -fsSL pdd-kit install.sh | bash"
  if curl -fsSL https://raw.githubusercontent.com/githubnext/pdd-kit/main/scripts/install.sh | bash >/dev/null 2>&1; then
    ok "pdd-kit installed (official installer)"
  else
    miss_line "pdd-kit" "curl https://raw.githubusercontent.com/githubnext/pdd-kit/main/scripts/install.sh | bash 手跑（可选依赖，缺了不挡；prove mode 需要）"
  fi
fi

# ---------------------------------------------------------------------------
# OpenRewrite cache warmup (optional) — the java yellow-bar mechanical-fix
# channel (scripts/java-rewrite.sh). Uses mvn dependency:get to pre-populate
# ~/.m2 with the two pinned artifacts; after this the channel runs offline.
# Needs an already-installed mvn (never installed here — using one has the
# java.build precedent, installing one does not). Failure degrades to MISS,
# the channel itself reports UNPROVEN, nothing blocks.
if command -v mvn >/dev/null 2>&1; then
  if python3 -c "
import sys; sys.path.insert(0, '${ROOT}/scripts/lib')
import java_rewrite
sys.exit(0 if java_rewrite.m2_cached() else 1)
" 2>/dev/null; then
    ok "openrewrite cache (rewrite-maven-plugin + rewrite-static-analysis 已缓存)"
  elif report_only; then
    miss_line "openrewrite cache" "optional; 黄条机械修通道在离线环境报 UNPROVEN"
  else
    echo "## mvn dependency:get (warm ~/.m2 for the rewrite channel)"
    if mvn -q dependency:get -Dartifact=org.openrewrite.maven:rewrite-maven-plugin:$(python3 -c "import sys; sys.path.insert(0,'${ROOT}/scripts/lib'); import java_rewrite; print(java_rewrite.PLUGIN_VERSION)") -Dtransitive=false >/dev/null 2>&1 \
       && mvn -q dependency:get -Dartifact=org.openrewrite.recipe:rewrite-static-analysis:$(python3 -c "import sys; sys.path.insert(0,'${ROOT}/scripts/lib'); import java_rewrite; print(java_rewrite.STATIC_ANALYSIS_VERSION)") >/dev/null 2>&1; then
      ok "openrewrite cache warmed"
    else
      miss_line "openrewrite cache" "mvn dependency:get 失败（需网络到 central）；黄条机械修通道保持 UNPROVEN，不挡"
    fi
  fi
else
  hint_line "openrewrite cache: 无 mvn，跳过预热（可选，黄条机械修通道报 UNPROVEN）"
fi

# ---------------------------------------------------------------------------
# companion skills. grilling is a locally-authored artifact (not a git repo,
# no upstream) — reported, never fabricated. setup-agents-docs and show-me
# have known upstreams; the clone IS the true source, the skill dir symlinks
# into it (portability-checklist shape). Optional skills degrade to WARN.
# Upstreams live on coding.jd.com (内网 git); outside that network the clone
# fails and degrades to MISS, which is honest — no mirror is guessed.

companion_upstream() {
  # clone a repo if absent, then symlink <name> into ~/.cursor/skills
  local name="$1" repo="$2" sub="$3"
  local dest="${HOME}/.cursor/skills/${name}"
  local clone="${DEPS_DIR}/$(basename "${repo%.git}")"
  [ -e "$dest" ] && { ok "companion skill ${name} (已存在，不覆盖)"; return 0; }
  if report_only; then
    [ -e "${clone}/${sub}" ] && { ok "companion skill ${name} (clone 在,缺链接)"; return 0; }
    miss_line "companion skill ${name}" "git clone ${repo} + symlink 真源到 ${dest}"
    return 0
  fi
  if [ ! -d "${clone}/.git" ]; then
    echo "## git clone ${repo}"
    mkdir -p "${DEPS_DIR}"
    git clone --depth 1 "$repo" "$clone" >/dev/null 2>&1 \
      || { miss_line "companion skill ${name}" "git clone ${repo} 失败（内网仓需在对应网络）"; return 0; }
  fi
  if [ -e "${clone}/${sub}/SKILL.md" ]; then
    ln -sfn "${clone}/${sub}" "$dest"
    ok "companion skill ${name} -> ${clone}/${sub}"
  else
    miss_line "companion skill ${name}" "${clone}/${sub} 无 SKILL.md（上游变了？）"
  fi
}

if [ -e "${HOME}/.cursor/skills/grilling/SKILL.md" ]; then
  ok "companion skill grilling"
else
  # grilling 真源必须是实目录（portability-checklist），本机手工产物，无上游可下载
  hint_line "grilling: 本地手工产物，无下载渠道；真源手放 ~/.cursor/skills/grilling/"
  miss_line "companion skill grilling" "true source must live at ~/.cursor/skills/grilling (S1/S2 强依赖)"
fi

companion_upstream setup-agents-docs git@coding.jd.com:UnityVision/agent-skills.git setup-agents-docs
companion_upstream show-me         git@coding.jd.com:UnityVision/code_repo_harness.git skills/show-me

# optional companions with no download channel — wrapper layers whose
# SKILL.md is authored here, not shipped by any upstream. Report only.
for opt in understand-anything super-linter; do
  if [ -e "${HOME}/.cursor/skills/${opt}/SKILL.md" ]; then
    ok "optional companion ${opt}"
  else
    hint_line "${opt}: 包装层无下载渠道（optional，缺失不挡交付）"
  fi
done

echo
if [ "${miss}" -gt 0 ]; then
  echo "install-deps: ${miss} MISS, ${warn} HINT（missing deps degrade features; 装好后重跑即愈）"
  exit 0   # MISS 是降级不是失败——python lane 照跑，与 --verify 的旧口径一致
fi
echo "install-deps: all satisfied (${warn} HINT)"
exit 0
