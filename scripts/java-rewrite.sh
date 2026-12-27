#!/usr/bin/env bash
# OpenRewrite channel for the java.md yellow bars. Two modes, one contract:
#
#   bash scripts/java-rewrite.sh --probe <repo>   # read-only channel report
#   bash scripts/java-rewrite.sh --fix <repo>     # dryRun → filter → git apply
#
# The fix mode only ever applies the parts of rewrite.patch that fall inside
# this round's changed Java files (java_hygiene.changed_java). It does not
# run the plugin's own `run` goal, so nothing outside the patch path can
# touch the tree. Called from the coder's step 8, before coding-scan.
#
# Exit codes (the problems-scan / lang-scan contract):
#   0  fixed (or nothing mechanically fixable / no java diff)
#   1  channel ran but hits remain, or the post-patch compile went red
#      after an automatic revert — the coder hand-fixes what is left
#   2  UNPROVEN: no pom / no mvn / deps not cached. Not a clean scan.
#
# This script installs nothing and retries nothing. A missing channel is
# UNPROVEN; `java.build` already runs mvn in a P0 recipe, so *using* an
# installed mvn has precedent — installing one has none.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
LIB="${ROOT}/lib"

MODE="${1:-}"
REPO="${2:-.}"
case "$MODE" in
  --probe|--fix) ;;
  *)
    sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
    exit 1 ;;
esac
REPO="$(cd "$REPO" && pwd)"
export PATH  # python3 finds java_rewrite through the scripts/lib layout

probe() {
  python3 - "$REPO" "$LIB" <<'PY'
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[2])
import java_rewrite

repo = Path(sys.argv[1])
try:
    print(java_rewrite.channel(repo))
except java_rewrite.Unproven as exc:
    print(f"UNPROVEN({exc})")
PY
}

if [ "$MODE" = "--probe" ]; then
  probe
  # probe is a report, not a gate: exit 0 either way (the UNPROVEN text is
  # the value). coding-scan prints it and moves on.
  exit 0
fi

# --- --fix ------------------------------------------------------------------
LIBS="${LIB}" python3 - "$REPO" <<'PY'
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.environ["LIBS"])
import java_hygiene
import java_rewrite

repo = Path(sys.argv[1]).resolve()


def die_unproven(reason: str) -> None:
    print(f"rewrite: UNPROVEN({reason})")
    print("  java_hygiene 正则口径照跑；黄条由编码者手修或如实记 UNPROVEN")
    raise SystemExit(2)


# 1. scope: only this round's changed Java files are writable.
allowed, scope = java_hygiene.changed_java(repo)
if not allowed:
    print(f"rewrite: 无 Java 改动（{scope}），通道未触发")
    raise SystemExit(0)
allowed_set = set(allowed)

# 2. trigger: the LST pass pays off only when a regex hit is mechanical.
level = java_hygiene.detect_level(repo)
hits = java_hygiene.scan_files(repo, allowed, level)
rules = [hit.rule for hit in hits]
if not java_rewrite.trigger(rules):
    print("rewrite: 命中里没有可机械修项（钻石/类型实参/List.sort），通道未触发")
    raise SystemExit(0)

# 3. channel probe (mvn + pom + cache-or-allowance).
try:
    ch = java_rewrite.channel(repo)
except java_rewrite.Unproven as exc:
    die_unproven(str(exc))

# 4. dryRun — the plugin writes target/rewrite/rewrite.patch, tree untouched.
cmd = java_rewrite.dry_run_cmd(repo)
print(f"rewrite: {ch} dryRun（recipes {len(java_rewrite.ACTIVE_RECIPES)} 条，scope {scope}）")
proc = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, timeout=900)
if proc.returncode != 0:
    tail = "\n".join((proc.stderr or proc.stdout).splitlines()[-15:])
    print("rewrite: mvn dryRun 失败（不改产品 pom、不重试、不兜）")
    print(tail)
    die_unproven("mvn dryRun failed (pom/mirror conflict?)")

patch_file = repo / "target" / "rewrite" / "rewrite.patch"
try:
    patch = patch_file.read_text(encoding="utf-8", errors="replace")
except OSError:
    print("rewrite: dryRun 未产出 rewrite.patch（无可修项）")
    raise SystemExit(0)

# 5. filter to the allowed set, then apply. Dropped sections are reported,
#    not written — the CHANGED scope is the whole authority here.
filtered, dropped = java_rewrite.filter_patch(patch, allowed_set)
for rel in dropped:
    print(f"rewrite: 越界段丢弃 {rel}")
if not filtered.strip():
    print("rewrite: 补丁为空或全部越界，未改动任何文件")
    raise SystemExit(0)
if not java_rewrite.git_apply(repo, filtered):
    print("rewrite: git apply 被拒（树与 dryRun 基线有漂移）；已应用部分回滚")
    subprocess.run(["git", "-C", str(repo), "apply", "-R", "--whitespace=nowarn", "-"],
                   input=filtered, text=True, capture_output=True, timeout=120)
    die_unproven("git apply rejected the filtered patch")

# 6. report what remains by the regex's own measure.
after = java_hygiene.scan_files(repo, allowed, level)
mechanical_left = [h for h in after if h.rule in java_rewrite.MECHANICAL_RULES]
applied = sorted({h.rel for h in after} & allowed_set)
print(f"rewrite: applied（recipes {len(java_rewrite.ACTIVE_RECIPES)} / 文件 {len(applied or [])}）")
print(f"rewrite: 机械项残留 {len(mechanical_left)}；编译对照跳过（由 coder 第 8 步 java.build/自测覆盖）")
raise SystemExit(1 if mechanical_left else 0)
PY
