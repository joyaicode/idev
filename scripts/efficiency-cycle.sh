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
SIGNAL="$(python3 - "$TMP/now.json" "$PREVIOUS" <<'PY'
import json, sys
now = json.load(open(sys.argv[1]))
try:
    before = json.load(open(sys.argv[2]))
except (OSError, ValueError):
    before = None
s, r = now["slow"], now["repeated"]
hits = []
if s["foreground_sleep_s"] >= 60:
    hits.append("foreground-sleep: %.0f min of sleeping in the foreground" % (s["foreground_sleep_s"] / 60))
if s["long_steps"] and s["long_steps_s"] / max(1, s["model_s"]) >= 0.30:
    hits.append("long-steps: %d steps over 30s take %.0f%% of model time" % (
        s["long_steps"], 100 * s["long_steps_s"] / max(1, s["model_s"])))
if r["test_runs"] and r["tests"]:
    top_file, top_n = r["tests"][0]
    median = sorted(n for _, n in r["tests"])[len(r["tests"]) // 2]
    if top_n >= 8 and top_n >= 4 * max(1, median):
        hits.append("repeated-test: %s ran %d times; the median test file ran %d" % (top_file, top_n, median))
conductor = now["conductor"]
if conductor["gate_request"] or conductor["terminal"]:
    hits.append("conductor: opened %d gate(s) for a signoff and asked for %d line(s) to be run; "
                "a signoff is the person's words in the conversation, or machine checks" % (
                    conductor["gate_request"], conductor["terminal"]))
if conductor["turns"] and conductor["asks"] >= 6 * conductor["turns"]:
    hits.append("conductor: offered a choice %d times in %d turns; each offer costs the person a turn" % (
        conductor["asks"], conductor["turns"]))
for row in now["delegations"]["kinds"]:
    if row["n"] >= 4 and row["retries"] * 4 >= row["n"]:
        hits.append("done-over: %s was sent back and done again %d of %d" % (
            row["kind"], row["retries"], row["n"]))
        break
if before is not None:
    b = before["slow"]
    was, is_ = b.get("foreground_sleep_s", 0), s["foreground_sleep_s"]
    if was >= 60 and is_ < was / 2:
        hits.append("improved: foreground sleep %.0f -> %.0f min" % (was / 60, is_ / 60))
    elif was < 60 and is_ >= 120:
        hits.append("regressed: foreground sleep %.0f -> %.0f min" % (was / 60, is_ / 60))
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
