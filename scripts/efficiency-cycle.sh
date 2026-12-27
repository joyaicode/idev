#!/usr/bin/env bash
# One turn of the efficiency loop: measure, compare with the last turn, draft.
#
#   bash scripts/efficiency-cycle.sh              # run it (writes the receipt and the draft)
#   bash scripts/efficiency-cycle.sh --dry-run    # print what would be written, write nothing
#
# Reads only what is on disk. What it writes:
#   state/reviews/efficiency-latest.md     this turn's report
#   state/reviews/efficiency-status.env    signal= and the paths, for the scheduler
#   state/reviews/efficiency-previous.json last turn's numbers, for the next comparison
#   state/reviews/efficiency-draft.md      what to optimize next, or "(none)"
#
# signal=yes when a number is worth a person's attention this turn. The draft
# is a starting point with evidence beside it; a change to a rule or a script
# still goes through proposal, grill and a person's confirmation.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
S="${ROOT}/scripts"
OUT="${ROOT}/state/reviews"
DRY=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --help|-h) sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown: $arg" >&2; exit 2 ;;
  esac
done
mkdir -p "$OUT"

PREVIOUS="${OUT}/efficiency-previous.json"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/idev-efficiency.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

# 1. Measure the last day, and 2. compare it with the previous turn.
python3 "$S/efficiency-review.py" --days 1 --json > "$TMP/now.json"
if [ -f "$PREVIOUS" ]; then
  python3 "$S/efficiency-review.py" --days 1 --since "$PREVIOUS" > "$TMP/report.md"
else
  python3 "$S/efficiency-review.py" --days 1 > "$TMP/report.md"
  printf '%s\n' "" "## since last time" "first turn: no previous numbers to compare with" >> "$TMP/report.md"
fi

# 3. Decide whether anything in this turn is worth a person's attention.
#    The thresholds name the shapes this loop exists for: sleeping in the
#    foreground, long single steps, one test file run far more often than the
#    rest. They are not a score and do not block anything.
SIGNAL="$(python3 - "$TMP/now.json" "$PREVIOUS" "$S" <<'PY'
import importlib.util
import json
import sys
from pathlib import Path

# The thresholds live in efficiency-review.py so they can be tested; this
# heredoc only loads them and prints the result.
_spec = importlib.util.spec_from_file_location("er", Path(sys.argv[3]) / "efficiency-review.py")
er = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(er)
now = json.load(open(sys.argv[1]))
try:
    before = json.load(open(sys.argv[2]))
except (OSError, ValueError):
    before = None
hits = er.signals(now, before)
print("signal=%s" % ("yes" if hits else "no"))
for hit in hits:
    print("HIT " + hit)
PY
)"
SIGNAL_LINE="$(printf '%s\n' "$SIGNAL" | sed -n 's/^signal=//p' | head -1)"
HITS="$(printf '%s\n' "$SIGNAL" | grep '^HIT ' || true)"

# The draft: the hits and the evidence, and nothing decided.
DRAFT="${OUT}/efficiency-draft.md"
{
  printf '# 效率优化草稿 %s\n\n' "$(date +%Y%m%d-%H%M)"
  printf 'status: draft\n'
  printf 'at: %s\n' "$(date -Iseconds)"
  printf 'source: scripts/efficiency-cycle.sh\n\n'
  printf -- '---\n\n'
  if [ -z "${HITS}" ]; then
    printf '本周期没有需要处理的效率问题。\n\n'
  else
    printf '**这是草稿，不是决定。** 按 `references/self-evolution.md`：提案 → 拷问 → 人确认 → 落地。不得把它标成已落地。\n\n'
    printf '## 本周期的信号\n\n'
    printf '%s\n\n' "${HITS}" | sed 's/^HIT /- /'
    printf '## 要改什么\n\n（待填：每条信号对应的改法，写明改哪一页或哪个脚本。）\n\n'
    printf '## 上个周期的优化效果\n\n'
    # The comparison lines, indented, with the heading and the blank lines dropped.
    sed -n '/^## since last time/,$p' "$TMP/report.md" | sed '1d' | grep -v '^$' | sed 's/^/    /'
    printf '\n\n## 证据\n\n本周期报告：`state/reviews/efficiency-latest.md`。\n\n'
  fi
  printf -- '---\n\n'
  cat "$TMP/report.md"
} > "$TMP/draft.md"

# Inbox echo: each HIT shape lands as a tag-stamped inbox entry so a shape
# recurring across days accumulates toward verify/SKILL.md §5's
# "same tag >= 2 -> propose". The draft stays the human-facing report; the
# inbox entry is the part the self-evolution loop can count. Not a
# gate, not a decision — a tally. Dry-run writes nothing here either.
if [ -n "${HITS}" ] && [ "$DRY" != "1" ]; then
  INBOX_DIR="$(python3 - "$ROOT" <<'PY'
import sys
sys.path.insert(0, sys.argv[1] + "/scripts/lib")
import product_sink
print(product_sink.sink_dir("inbox"))
PY
)"
  mkdir -p "$INBOX_DIR"
  STAMP="$(date +%Y%m%dT%H%M%S%3N)"
  printf '%s\n' "$HITS" | sed 's/^HIT //' | cut -d: -f1 | while read -r TAG; do
    [ -n "$TAG" ] || continue
    F="$INBOX_DIR/efficiency-$TAG--$STAMP.yaml"
    # One file per shape per run; a rerun the same second does not clobber.
    [ -e "$F" ] && F="$INBOX_DIR/efficiency-$TAG--$STAMP-$RANDOM.yaml"
    {
      echo "schema_version: 1"
      echo "feature: '-'"
      echo "status: pending"
      echo "tags:"
      echo "- efficiency"
      echo "- $TAG"
      echo "note: 'efficiency-cycle HIT; report: state/reviews/efficiency-latest.md; draft: state/reviews/efficiency-draft.md'"
    } > "$F"
    echo "inbox $F"
  done
fi

if [ "$DRY" = "1" ]; then
  echo "DRY-RUN: would write $OUT/efficiency-latest.md, $OUT/efficiency-status.env, $DRAFT, $PREVIOUS"
  printf 'signal=%s\n%s\n' "${SIGNAL_LINE:-no}" "$HITS"
  exit 0
fi

cp "$TMP/report.md" "$OUT/efficiency-latest.md"
cp "$TMP/now.json" "$PREVIOUS"
cp "$TMP/draft.md" "$DRAFT"
{
  echo "signal: ${SIGNAL_LINE:-no}"
  echo "at: $(date -Iseconds)"
  echo "report: $OUT/efficiency-latest.md"
  echo "draft: $DRAFT"
} > "$OUT/efficiency-status.env"
echo "signal=${SIGNAL_LINE:-no}"
printf '%s\n' "$HITS"
echo "report $OUT/efficiency-latest.md"
echo "draft $DRAFT"
