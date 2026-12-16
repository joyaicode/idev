#!/usr/bin/env bash
# Install idev's five execution agents for the Codex CLI (~/.codex/agents/).
#
#   link-codex-agents.sh            generated toml -> ~/.codex/agents/
#   link-codex-agents.sh --unlink   remove them
#   link-codex-agents.sh --check    report what is installed, change nothing
#
# Codex custom agents are TOML, so this cannot symlink agents/*.md like
# link-agents.sh does for Claude Code and Cursor. The chain is:
#
#   agents/*.md  --gen-codex-agents.py-->  scripts/generated/codex-agents/*.toml
#              --copy-->                    ~/.codex/agents/*.toml
#
# The true source stays agents/*.md; the generated toml is always rebuilt
# before installing, so drift cannot ship. The destination is a copy, not a
# symlink — a stale copy with local edits is REFUSED, never overwritten
# (the same rule link-agents.sh applies to non-symlink destinations).
#
# Codex reads user-level skills from ~/.agents/skills/ — idev already has
# ~/.agents/skills/idev from link-idev-aliases.sh, so the conductor skill
# needs nothing here.
#
# Roles on disk are not enough: V2 multi-agent tools are stable but off by
# default, so `spawn_agent` stays unavailable. This script therefore enables
# (checks, unlinks) the host runtime through codex-multi-agent-config.py in
# the same operation — "five toml files" and "a runtime that can spawn them"
# never drift apart, and a half install is visible to --check.
#
# Known limit (2026-12 smoke, codex 0.177.4): a custom agent inherits the
# parent session's permissions and sandbox and cannot override them; whether
# the spawn tool is exposed depends on model/gateway — see the Codex section
# in references/AGENTS.md.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
CODEX_AGENTS_DIR="${HOME}/.codex/agents"
GEN_DIR="${REPO}/scripts/generated/codex-agents"

if [ "${1:-}" = "--check" ]; then
  # Regenerate in-memory comparison without touching the tree: reuse the
  # generator's own --check so there is exactly one drift definition.
  if ! python3 "${REPO}/scripts/gen-codex-agents.py" --check; then
    echo "link-codex-agents CHECK: 生成物与真源漂移 —— 跑 python3 scripts/gen-codex-agents.py" >&2
    exit 1
  fi
  miss=0
  echo "## ${CODEX_AGENTS_DIR}"
  for src in "${GEN_DIR}"/*.toml; do
    [ -e "$src" ] || continue
    dest="${CODEX_AGENTS_DIR}/$(basename "$src")"
    if [ -f "$dest" ] && cmp -s "$src" "$dest"; then
      echo "  OK   $(basename "$src")"
    elif [ -f "$dest" ]; then
      echo "  DRIFT $(basename "$src") 内容与生成物不一致（可能被手改）"
      miss=1
    else
      echo "  MISS $(basename "$src")"
      miss=1
    fi
  done
  if ! python3 "${REPO}/scripts/codex-multi-agent-config.py" --check; then
    echo "WARN codex multi-agent mode missing/drifted; run bash scripts/link-codex-agents.sh" >&2
    miss=1
  fi
  if [ -L "${HOME}/.agents/skills/idev" ] && [ -e "${HOME}/.agents/skills/idev" ]; then
    echo "OK   /idev skill visible to codex (~/.agents/skills/idev)"
  else
    echo "WARN ~/.agents/skills/idev missing — codex 读不到导体 skill；跑 bash scripts/link-idev-aliases.sh"
  fi
  echo
  if [ "$miss" -ne 0 ]; then
    echo "link-codex-agents CHECK: 有未安装或漂移项 —— 跑 bash scripts/link-codex-agents.sh"
    exit 1
  fi
  echo "link-codex-agents CHECK PASS"
  exit 0
elif [ "${1:-}" = "--unlink" ]; then
  python3 "${REPO}/scripts/codex-multi-agent-config.py" --unlink
  for src in "${GEN_DIR}"/*.toml; do
    [ -e "$src" ] || continue
    dest="${CODEX_AGENTS_DIR}/$(basename "$src")"
    if [ -f "$dest" ]; then
      rm -f "$dest"
      echo "GONE $dest"
    fi
  done
  echo "link-codex-agents PASS (unlinked)"
  exit 0
elif [ $# -gt 0 ]; then
  echo "FAIL unknown flag: $1" >&2
  echo "     用法: link-codex-agents.sh [--check|--unlink]" >&2
  exit 1
fi

# Never publish a definition set the generator cannot produce cleanly.
python3 "${REPO}/scripts/gen-codex-agents.py"
# Open the host runtime before copying roles: if the user's config refuses a
# controlled edit, stop with that message and leave no half-installed host.
python3 "${REPO}/scripts/codex-multi-agent-config.py"

fail=0
count=0
for src in "${GEN_DIR}"/*.toml; do
  [ -e "$src" ] || continue
  dest="${CODEX_AGENTS_DIR}/$(basename "$src")"
  if [ -f "$dest" ]; then
    if cmp -s "$src" "$dest"; then
      echo "OK   $dest"
    else
      echo "FAIL $dest 内容与生成物不一致（已被手改？）——不会覆盖，先确认再删" >&2
      fail=1
      continue
    fi
  fi
  mkdir -p "${CODEX_AGENTS_DIR}"
  cp "$src" "$dest"
  echo "OK   $dest <- $src"
  count=$((count + 1))
done

if [ "$fail" -ne 0 ]; then
  echo "link-codex-agents FAIL" >&2
  exit 1
fi
echo "link-codex-agents PASS  ($count 份新拷贝,共 $(ls "${GEN_DIR}"/*.toml | wc -l | tr -d ' ') 个定义)"
echo "HINT 宿主:  codex 重启会话后新定义生效（spawn_agent 用 agent_type: idev-coder 等五个执行者）"
echo "HINT 并行:  FANOUT 的同一条消息一次派出各片；V2 并发 8 路子会话（含导体共 9 槽）"
echo "HINT 关闭:  只关多子 Agent 模式用 python3 scripts/codex-multi-agent-config.py --unlink"
echo "HINT 冒烟:  怀疑派不出去时跑一次 python3 scripts/codex-multi-agent-config.py --smoke（会花一次模型调用）"
echo "HINT skill: /idev 经 ~/.agents/skills/idev 已对 codex 可见（link-idev-aliases.sh 装）"
echo "HINT 核对:  bash scripts/link-codex-agents.sh --check"
echo "HINT 撤销:  bash scripts/link-codex-agents.sh --unlink"
exit 0
