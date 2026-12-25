#!/usr/bin/env bash
# Arch check with a non-empty outside_impact list.
# The neighbor path is dismissed on its own line in design.md 影响面.
#
#   bash test/check-feature-outside-impact.sh
set -uo pipefail

IDEV="$(cd "$(dirname "$0")/.." && pwd -P)"
S="$(mktemp -d "${TMPDIR:-/tmp}/idev-outside.XXXXXX")"
trap 'rm -rf "$S"' EXIT
W="$S/w"
EX="$W/.idev/task/ex"
mkdir -p "$EX/verify" "$W/.idev/docs/spec" "$W/.git"
fails=0

python3 - "$IDEV" "$EX" "$W" <<'PY'
import shutil, sys
from pathlib import Path
idev, ex, work = map(Path, sys.argv[1:4])
base = idev / "deliver" / "references"
for src, dst in (("baseline.example.yaml", "baseline.yaml"), ("req.example.yaml", "req.yaml"),
                 ("arch.example.yaml", "arch.yaml"), ("deliver.example.yaml", "deliver.yaml"),
                 ("review.example.md", "review.md"), ("deliver-eval.example.md", "deliver-eval.md"),
                 ("design.example.md", "design.md")):
    shutil.copy(base / src, ex / dst)
shutil.copy(idev / "verify" / "references" / "plan.example.yaml", ex / "verify" / "plan.yaml")
(ex / "grill.md").write_text("convention: grilling\nfrontier: empty\nshared_understanding: true\n\n"
                             "❓ **Q1** - **scope**: x\n➡️ keep\n")
(work / ".idev" / "docs" / "spec" / "ex.md").write_text("x\n")
lens_root = work / ".idev" / "task" / "ex"
for stage, lenses in (("req-review", ("product",)), ("arch", ("product", "architect", "dev", "test", "ops"))):
    folder = lens_root / "review" / "lens" / stage
    folder.mkdir(parents=True, exist_ok=True)
    for lens in lenses:
        (folder / (lens + ".md")).write_text(
            "LENS: %s  FINDINGS: 0\n\n零 finding\n\nKNOWLEDGE: 3 轮\nUNPROVEN: 无\nREAD: -\n" % lens)
PY

python3 - "$EX" <<'PY'
import sys, yaml
from pathlib import Path
ex = Path(sys.argv[1])
baseline = yaml.safe_load((ex / "baseline.yaml").read_text(encoding="utf-8"))
baseline["sealed"] = True
yaml.safe_dump(baseline, (ex / "baseline.yaml").open("w", encoding="utf-8"), allow_unicode=True, sort_keys=False)
deliver = yaml.safe_load((ex / "deliver.yaml").read_text(encoding="utf-8"))
deliver["stage"] = "arch"
deliver["baseline_revision"] = 1
deliver["req_revision"] = 1
yaml.safe_dump(deliver, (ex / "deliver.yaml").open("w", encoding="utf-8"), allow_unicode=True, sort_keys=False)
arch = yaml.safe_load((ex / "arch.yaml").read_text(encoding="utf-8"))
arch["outside_impact"] = [{
    "path": "service-starter/src/main/java/com/example/approval/Replay.java",
    "symbol": "replay",
    "callers": ["service-starter/src/main/java/com/example/approval/Replay.java"],
}]
yaml.safe_dump(arch, (ex / "arch.yaml").open("w", encoding="utf-8"), allow_unicode=True, sort_keys=False)
design = (ex / "design.md").read_text(encoding="utf-8")
needle = "## 影响面\n"
insert = needle + "\nservice-starter/src/main/java/com/example/approval/Replay.java\n不动。基线 non_goal 写明不改 Replay。\n"
if needle not in design:
    raise SystemExit("design.md missing 影响面")
(ex / "design.md").write_text(design.replace(needle, insert, 1), encoding="utf-8")
PY

out="$(IDEV_ENGINE=python python3 "$IDEV/scripts/check-feature.py" --repo "$W" --feature ex --stage arch 2>&1)"; rc=$?
if [ "$rc" = 0 ] && printf '%s\n' "$out" | grep -q "outside_impact all addressed in design.md" && printf '%s\n' "$out" | grep -q "0 FAIL"; then
  echo "OK   arch outside_impact addressed"
else
  echo "FAIL arch outside_impact addressed (exit $rc)"
  printf '%s\n' "$out" | sed 's/^/     /'
  fails=$((fails + 1))
fi

echo
[ "$fails" = 0 ] && { echo "check-feature outside-impact PASS"; exit 0; }
echo "check-feature outside-impact FAIL ($fails)"; exit 1
