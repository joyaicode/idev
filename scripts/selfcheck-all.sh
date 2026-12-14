#!/usr/bin/env bash
# The README's seven-check chain as one entry point, in the order that makes
# the later conclusions valid. Each check's own header says why it is where
# it is; this wrapper only enforces two things README states in prose:
#
#   * the order is fixed — syntax-check first, because smoke cannot catch a
#     syntax error in smoke ("a script that will not parse never executes a
#     single assertion", see syntax-check.sh and failure-modes.md #11);
#   * a failure stops the chain — "前一道过不了后面的结论就不成立", so a
#     red check must not read as "5 of 7 passed".
#
#   bash scripts/selfcheck-all.sh          # all seven, in order
#   bash scripts/selfcheck-all.sh --list   # the chain, one line each
#
# The single checks stay as they are; this is a door, not a second copy of
# the logic. Every command here must stay idempotent and side-effect free
# outside the kernel's own scratch space.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd -P)"

# name|command — the order is the contract, do not reorder.
CHAIN=(
  "syntax|bash ${ROOT}/syntax-check.sh"
  "agents|python3 ${ROOT}/agents-check.py"
  "workflow|bash ${ROOT}/workflow-check.sh"
  "refs|bash ${ROOT}/refs-check.sh"
  "selfcheck|bash ${ROOT}/selfcheck.sh"
  "smoke|bash ${ROOT}/agent-smoke.sh"
  "health|bash ${ROOT}/healthcheck.sh"
)

if [ "${1:-}" = "--list" ]; then
  i=0
  for entry in "${CHAIN[@]}"; do
    i=$((i + 1))
    printf '%d. %s\n' "$i" "${entry%%|*}"
  done
  exit 0
fi
if [ $# -gt 0 ]; then
  echo "FAIL unexpected arg $1 (usage: selfcheck-all.sh [--list])" >&2
  exit 1
fi

SECONDS=0
step=0
failed=""
for entry in "${CHAIN[@]}"; do
  step=$((step + 1))
  name="${entry%%|*}"
  cmd="${entry#*|}"
  printf '[%d/%d] %s\n' "$step" "${#CHAIN[@]}" "$name" >&2
  if ! eval "$cmd" >"/tmp/idev-selfcheck-all-${name}.log" 2>&1; then
    echo >&2
    echo "selfcheck-all FAIL at step ${step}/${#CHAIN[@]}: ${name}" >&2
    tail -20 "/tmp/idev-selfcheck-all-${name}.log" >&2
    remaining=$(( ${#CHAIN[@]} - step ))
    echo "后面的 ${remaining} 道没有跑 —— 前一道过不了,后面的结论就不成立" >&2
    exit 1
  fi
done

echo "selfcheck-all PASS: ${#CHAIN[@]} checks in order (${SECONDS}s)"
