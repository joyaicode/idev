#!/usr/bin/env bash
# Parse every script without running it.
#
#   bash scripts/syntax-check.sh
#
# This runs BEFORE smoke.sh, because smoke cannot catch a syntax error in
# smoke: a script that will not parse never executes a single assertion,
# and `bash` says nothing until you try to run it.
#
# That is not hypothetical. smoke.sh carried an unparseable heredoc for
# several rounds of "smoke covers this" — a fixture containing a literal
# "BLOCKED(" inside a $(...)-wrapped heredoc made bash count that paren,
# and the reported error landed 300 lines away at EOF. See
# references/failure-modes.md.
#
# Both checks are pure parsing with no side effects: `bash -n` never runs
# a command, and ast.parse never imports anything.
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$REPO"
fail=0

echo "== bash"
# scripts/*.sh plus the shell helpers under test/: record.sh is the golden
# recorder, so a parse error there kills the golden job mid-run, and smoke
# cannot catch it — the same blind spot that hid the heredoc bug above.
for f in scripts/*.sh test/*.sh test/*/*.sh; do
  [ -e "$f" ] || continue
  out="$(bash -n "$f" 2>&1)"
  if [ -n "$out" ]; then
    printf '  FAIL %s\n' "$f"
    printf '%s\n' "$out" | sed 's/^/       /'
    fail=$((fail + 1))
  else
    printf '  ok   %s\n' "$f"
  fi
done

echo "== python"
if ! python3 - <<'PY'; then
import ast
import pathlib
import sys

bad = 0
# scripts/ plus the python fixtures under test/: r2_check.py is exec'd by
# promptfoo configs, so the only thing that ever parses it is this loop —
# an eval run is far too late to learn about a syntax error.
roots = (pathlib.Path("scripts"), pathlib.Path("test"))
paths = sorted(p for root in roots for p in root.rglob("*.py"))
for path in paths:
    try:
        ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError as exc:
        print(f"  FAIL {path}:{exc.lineno} {exc.msg}")
        bad += 1
    except OSError as exc:
        print(f"  FAIL {path}: {exc.strerror}")
        bad += 1
    else:
        print(f"  ok   {path}")
sys.exit(1 if bad else 0)
PY
  fail=$((fail + 1))
fi

echo "== raw yaml import guard"
# safeyaml is the reader contract for the kernel's yaml ledgers (bad file →
# skip+warn, never a dead view) and the one serializer (one dialect on
# disk). A script importing yaml directly re-opens the door the library
# closed: five readers, five failure behaviours, three output dialects.
# Guard: scripts/ and scripts/lib/ non-test .py may import yaml directly
# only with a reason, i.e. only from this list.
if ! python3 - <<'PY'; then
import pathlib
import re
import sys

# Allowlist — each entry keeps raw yaml with its reason, and the reason is
# part of the contract: remove the reason, remove the entry.
ALLOWLIST = {
    # safeyaml itself and its representer twin ARE the yaml layer.
    "scripts/lib/safeyaml.py",
    "scripts/lib/yaml_representers.py",
    # load_yaml parses person/agent-authored run.yaml of any shape; mapping()
    # would flatten "broken" and "not a mapping" into one None.
    "scripts/workflow.py",
    # ticket_yaml re-raises parse failures with the parser's own words —
    # selfcheck's "while parsing" lock reads them; mapping still via safeyaml.
    "scripts/ticket_yaml.py",
    # State text must be byte-identical to gate.go's safe_dump(sort_keys=True)
    # — the ledger dialect (sort_keys=False) would calibrate a different gate.
    "scripts/harvest_decision_cases.py",
    # Question set / people list are list-topped yaml; safeyaml is mappings-only.
    "scripts/knowledge.py",
    "scripts/lib/workflow_spec.py",
    # people/staffing files are list-or-mapping; safeyaml is mappings-only.
    "scripts/lib/staffing.py",
    # drive_mode keeps a PyYAML-absent fallback so drive decisions survive
    # on machines without the library (its documented contract).
    "scripts/lib/drive_mode.py",
}
PATTERN = re.compile(r"^\s*(?:import yaml\b|from yaml\b)", re.MULTILINE)
bad = 0
paths = sorted(
    p for p in pathlib.Path("scripts").rglob("*.py")
    if "test" not in p.name and "__pycache__" not in p.parts
)
for path in paths:
    rel = path.as_posix()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"  FAIL {rel}: {exc.strerror}")
        bad += 1
        continue
    if rel in ALLOWLIST:
        print(f"  allow {rel}")
        continue
    if PATTERN.search(text):
        print(f"  FAIL {rel}: raw `import yaml`/`from yaml` — use scripts/lib/safeyaml.py, or add an allowlist entry with a reason")
        bad += 1
    else:
        print(f"  ok   {rel}")
sys.exit(1 if bad else 0)
PY
  fail=$((fail + 1))
fi

echo
if [ "$fail" -ne 0 ]; then
  echo "syntax-check FAIL"
  exit 1
fi
echo "syntax-check PASS"
exit 0
