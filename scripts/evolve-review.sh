#!/usr/bin/env bash
# Mine traces / inbox / reviews. Product sessions write under <repo>/.idev/.
# Conductor sessions with no current product write under state/.
# Never modifies SKILL.md / schema / ledger.phase.
# Usage: evolve-review.sh [--dry-run] [--window N] [--review-days N]
# Signal = HARD>0 or inbox hot tags only; reviews are soft (≤ review-days, default 7).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SINK=(python3 "$ROOT/scripts/lib/product_sink.py")
PROPOSALS="${IDEV_PROPOSALS_DIR:-$("${SINK[@]}" proposals --mkdir)}"
INBOX="${IDEV_INBOX_DIR:-$("${SINK[@]}" inbox)}"
REVIEWS="${IDEV_REVIEWS_DIR:-$("${SINK[@]}" reviews --mkdir)}"
WINDOW=50
REVIEW_DAYS="${IDEV_EVOLVE_REVIEW_DAYS:-7}"
DRY=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --window) shift_next=window ;;
    --review-days) shift_next=review_days ;;
    --help|-h)
      echo "usage: $0 [--dry-run] [--window N] [--review-days N]"
      exit 0
      ;;
    *)
      if [[ "${shift_next:-}" == "window" ]]; then
        WINDOW="$arg"; shift_next=
      elif [[ "${shift_next:-}" == "review_days" ]]; then
        REVIEW_DAYS="$arg"; shift_next=
      elif [[ "$arg" =~ ^[0-9]+$ ]]; then
        WINDOW="$arg"
      else
        echo "unknown: $arg" >&2
        exit 2
      fi
      ;;
  esac
done

mkdir -p "$PROPOSALS"
STAMP="$(date +%Y%m%d-%H%M%S)"
OUT_DRAFT="$PROPOSALS/${STAMP}-evolve-review.md"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# 1) audit-traces
AUDIT_OUT="$TMP/audit.txt"
if bash "$ROOT/scripts/audit-traces.sh" "$WINDOW" >"$AUDIT_OUT" 2>&1; then
  :
else
  # non-strict: capture anyway
  true
fi
HARD="$(sed -n 's/^HARD_COUNT=//p' "$AUDIT_OUT" | tail -1)"
HARD="${HARD:-0}"

# 2) inbox tag histogram (exclude ok)
python3 - "$INBOX" "$TMP/inbox.json" <<'PY'
import json, os, sys, glob
inbox = sys.argv[1]
out = sys.argv[2]
counts = {}
items = []
for path in sorted(glob.glob(os.path.join(inbox, "*.yaml")) + glob.glob(os.path.join(inbox, "*.yml"))):
    tags = []
    note = ""
    feature = ""
    status = ""
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        continue
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("feature:"):
            feature = s.split(":", 1)[1].strip().strip('"')
        elif s.startswith("status:"):
            status = s.split(":", 1)[1].strip()
        elif s.startswith("note:"):
            note = s.split(":", 1)[1].strip().strip('"')
        elif s.startswith("- "):
            tag = s[2:].strip().strip('"')
            if tag and not tag.startswith("#"):
                tags.append(tag)
    # only count when we saw a tags: block — crude: any - lines after tags:
    if "tags:" not in text:
        tags = []
    # consumed / archived inbox must not re-heat evolve-review
    if status.lower() in ("consumed", "archived", "resolved"):
        continue
    for t in tags:
        if t == "ok":
            continue
        counts[t] = counts.get(t, 0) + 1
    if tags and any(t != "ok" for t in tags):
        items.append({"path": path, "feature": feature, "tags": tags, "note": note, "status": status})
payload = {"counts": counts, "items": items, "hot": [t for t, c in sorted(counts.items(), key=lambda x: -x[1]) if c >= 2]}
open(out, "w", encoding="utf-8").write(json.dumps(payload, ensure_ascii=False, indent=2))
print(f"inbox_non_ok={sum(counts.values())} hot_tags={payload['hot']}")
PY

# 3) recent reviews mentioning gaps (mtime within REVIEW_DAYS; soft only)
python3 - "$REVIEWS" "$TMP/reviews.txt" "$REVIEW_DAYS" <<'PY'
import os, sys, re, time
reviews = sys.argv[1]
out = sys.argv[2]
days = int(sys.argv[3])
cutoff = time.time() - days * 86400
pat = re.compile(r"缺口|缺陷|FAIL|假绿|skill-unclear|missed-impact|schema-gap|未对齐", re.I)
skip = re.compile(r"evolve-review-receipt|self-evolution|evolve-landed|skill-unclear-evolve", re.I)
rows = []
if os.path.isdir(reviews):
    files = []
    for name in os.listdir(reviews):
        if not name.endswith(".md") or skip.search(name):
            continue
        p = os.path.join(reviews, name)
        try:
            mtime = os.path.getmtime(p)
        except OSError:
            continue
        if mtime < cutoff:
            continue
        files.append((mtime, p, name))
    files.sort(reverse=True)
    for _, p, name in files[:20]:
        try:
            text = open(p, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        if pat.search(text):
            hit = next((ln.strip() for ln in text.splitlines() if pat.search(ln)), name)
            rows.append(f"- `{name}`: {hit[:160]}")
open(out, "w", encoding="utf-8").write("\n".join(rows) if rows else "(none)")
print(f"review_hits={len(rows)} review_days={days}")
PY

# 4) open proposals (+ stale/draft age as hard signal)
# Auto-empty drafts (source=evolve-review.sh, 要改什么 still （待填）) are
# receipts, not work items — excluded from stale_n so the signal doesn't
# feed on its own residue (20261227-proactive-evolution-loop.md). The
# curator archives them on sight.
STALE_DAYS="${IDEV_PROPOSAL_STALE_DAYS:-14}"
python3 - "$PROPOSALS" "$TMP/open.txt" "$TMP/stale_n.txt" "$STALE_DAYS" <<'PY'
import os, sys, re, time
prop, out, stale_out, stale_days = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
rows = []
stale_n = 0
auto_empty_n = 0
cutoff = time.time() - stale_days * 86400
closed = {"landed", "archived", "rejected", "ga"}


def is_auto_empty_draft(text):
    if not re.search(r"(?m)^source:\s*evolve-review\.sh\b", text):
        return False
    body = re.search(r"(?ms)^## 要改什么.*?(?=^## |\Z)", text)
    if not body:
        return False
    section = body.group(0)
    if "候选" in section:  # evidence lines were assembled — not empty
        return False
    return "（待填）" in section or "(待填)" in section


for name in sorted(os.listdir(prop)) if os.path.isdir(prop) else []:
    if not name.endswith(".md"):
        continue
    p = os.path.join(prop, name)
    try:
        text = open(p, encoding="utf-8", errors="replace").read(4000)
        mtime = os.path.getmtime(p)
    except OSError:
        continue
    m = re.search(r"^\s*[-*]?\s*status:\s*(\S+)", text, re.M)
    status = (m.group(1) if m else "unknown").strip().strip('"').lower()
    if status in closed:
        continue
    age = int((time.time() - mtime) / 86400)
    mark = ""
    if is_auto_empty_draft(text):
        auto_empty_n += 1
        mark = " AUTO_EMPTY"
    elif status == "stale" or (mtime < cutoff and status in ("draft", "unknown", "open", "partial")):
        stale_n += 1
        mark = " STALE_SIGNAL"
    rows.append(f"- `{name}` status={status} age={age}d{mark}")
open(out, "w", encoding="utf-8").write("\n".join(rows) if rows else "(none)")
open(stale_out, "w", encoding="utf-8").write(str(stale_n))
print(f"open_proposals={len(rows)} stale_proposals={stale_n} auto_empty={auto_empty_n} stale_days={stale_days}")
PY

HOT="$(python3 -c "import json; d=json.load(open('$TMP/inbox.json')); print(','.join(d.get('hot') or []) or '(none)')")"
INBOX_N="$(python3 -c "import json; d=json.load(open('$TMP/inbox.json')); print(sum((d.get('counts') or {}).values()))")"
# Hot-tag inbox items, 3 lines max per tag — evidence lines for the draft's
# 要改什么 section so a signal draft is never born empty (20261227-
# proactive-evolution-loop.md). Counts only beyond the cap.
HOT_ITEMS="$(python3 - "$TMP/inbox.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
hot = d.get("hot") or []
items = d.get("items") or []
if not hot:
    print("(none)")
else:
    for tag in hot:
        matched = [i for i in items if tag in (i.get("tags") or [])]
        for i in matched[:3]:
            print(f"- [{tag}] {i.get('path','?')}: {i.get('note','')[:120]}")
        if len(matched) > 3:
            print(f"- [{tag}] …共 {len(matched)} 条，只列前 3")
PY
)"
REVIEW_BODY="$(cat "$TMP/reviews.txt")"
OPEN_BODY="$(cat "$TMP/open.txt")"
STALE_N="$(cat "$TMP/stale_n.txt")"
AUDIT_SNIP="$(grep -E 'HARD|ALERT|multi-exec|seal-write|WARN|FAIL' "$AUDIT_OUT" | head -40 || true)"

# 4b) capability / knowledge observation sections (facts only; never a signal
# by themselves — cold capabilities and zero-hit numbers are observations for
# a person to read, per 20261108-capability-and-knowledge-metrics.md)
CAP_OUT="$TMP/capability.txt"
if ! python3 "$ROOT/scripts/capability-metrics.py" >"$CAP_OUT" 2>&1; then
  echo "(capability-metrics failed)" >"$CAP_OUT"
fi
# Capability rows are observations only. Their quality facts are quoted from
# agent-metrics and locked by selfcheck, so there is no second signal here.
CAP_SIGNAL="no"
KNOW_OUT="$TMP/knowledge.txt"
if [[ -n "${IDEV_PRODUCT_REPO:-}" ]]; then
  KNOW_SIGNAL_OUT="$TMP/knowledge-signal.txt"
  if ! python3 "$ROOT/scripts/knowledge-metrics.py" --repo "${IDEV_PRODUCT_REPO}" >"$KNOW_OUT" 2>&1; then
    echo "(knowledge-metrics failed)" >"$KNOW_OUT"
  fi
  if ! python3 "$ROOT/scripts/knowledge-metrics.py" --repo "${IDEV_PRODUCT_REPO}" --signal >"$KNOW_SIGNAL_OUT" 2>&1; then
    echo "signal=no" >"$KNOW_SIGNAL_OUT"
  fi
  KNOW_SIGNAL="$(sed -n 's/^signal=//p' "$KNOW_SIGNAL_OUT" | head -1)"
else
  echo "(no IDEV_PRODUCT_REPO set; static-only view below)"
  if ! python3 "$ROOT/scripts/knowledge-metrics.py" --kernel "$ROOT" >"$KNOW_OUT" 2>&1; then
    echo "(knowledge-metrics failed)" >"$KNOW_OUT"
  fi
  KNOW_SIGNAL="no"
fi
# Hit-vs-effect side-by-side: delegation records whose report carries a
# TABLE_HIT line vs the window mean (duration, sent-back). Reads the same
# records efficiency-review reads (record_paths), nothing recomputed.
# Sample < 10 hit records prints 样本不足, no conclusion
# (20261227-evolution-evidence-chain.md).
KNOW_EFFECT_OUT="$TMP/know-effect.txt"
if [[ -n "${IDEV_PRODUCT_REPO:-}" ]]; then
  python3 - "$IDEV_PRODUCT_REPO" "$KNOW_EFFECT_OUT" <<'PY'
import sys
from datetime import datetime, timedelta
repo, out = sys.argv[1], sys.argv[2]
sys.path.insert(0, "scripts")
sys.path.insert(0, "scripts/lib")
import record_paths  # noqa: E402
import safeyaml  # noqa: E402
import delegation  # noqa: E402

cutoff = datetime.now().astimezone() - timedelta(days=14)
hit = []
plain = []
repo_path = None
try:
    from pathlib import Path
    repo_path = Path(repo)
except Exception:
    pass
if repo_path and repo_path.is_dir():
    loaded = []
    for pattern in record_paths.REPO_GLOBS:
        for path in sorted(repo_path.glob(pattern)):
            record = safeyaml.mapping(path)
            if record is not None:
                loaded.append((path, record))
    pairs = record_paths.distinct(loaded)
    kinds = record_paths.attempt_kinds(pairs)
    for path, record in pairs:
        started = str(record.get("started_at") or "")
        if not started or not started[:10] >= cutoff.date().isoformat():
            continue
        raw = str((record.get("report") or {}).get("raw") or "")
        table_hit = bool(delegation.S0_TABLE_HIT.search(raw))
        retried = kinds[path] == "retry"
        row = (table_hit, retried)
        (hit if table_hit else plain).append(row)
    n = len(hit) + len(plain)
    if not hit:
        text = f"窗口内无 TABLE_HIT 命中轮次（总委派 {n}）"
    elif len(hit) < 10:
        text = f"命中轮次 {len(hit)} 个，总委派 {n} —— 样本不足，只计数不下结论"
    else:
        h_retry = sum(1 for _, r in hit if r)
        p_retry = sum(1 for _, r in plain if r)
        hr = h_retry / len(hit)
        pr = (p_retry / len(plain)) if plain else float("nan")
        text = (f"命中轮次 n={len(hit)} 重派率 {hr:.0%}  vs 未命中 n={len(plain)} "
                f"重派率 {pr:.0%}（并排事实，不是因果结论）")
else:
    text = "(产品仓不可读，本节略)"
open(out, "w", encoding="utf-8").write(text)
PY
else
  echo "(无产品仓，本节略)" >"$KNOW_EFFECT_OUT"
fi

SIGNAL=0
[[ "$HARD" != "0" ]] && SIGNAL=1
[[ "$HOT" != "(none)" ]] && SIGNAL=1
[[ "$STALE_N" != "0" ]] && SIGNAL=1
# reviews are soft: never raise signal alone (debounce historical 缺口 mentions)
# capability observations stay counts for a person, never a signal. The
# knowledge signal is nudge candidate 8 only; a person still says yes first.
[[ "$CAP_SIGNAL" == "yes" ]] && SIGNAL=1
[[ "$KNOW_SIGNAL" == "yes" ]] && SIGNAL=1

TITLE_DATE="$(date +%Y%m%d)"

# 认知老化（20261227-stale-cognition-purge.md）：lessons check 的 WARN 行 +
# 各状态条目的 id/at/uses 并排。只列事实，不设天数阈值（没有 last_used 字段，
# 算不出「未用」），不抬 signal，处置仍由人 promote/retire（retire 要 --why）。
# 跑在两份 BODY 定义之前——heredoc 里的 ${LESSONS_AGE_BODY} 在展开时求值。
LESSONS_AGE_OUT="$TMP/lessons-age.txt"
if python3 "$ROOT/scripts/lessons.py" check >"$TMP/lessons-check.txt" 2>"$TMP/lessons-check.err"; then
  # check 的 WARN 打在 stderr；合并进采集（否则 WARN 不可见）
  cat "$TMP/lessons-check.err" >>"$TMP/lessons-check.txt" 2>/dev/null || true
  python3 - "$ROOT" "$LESSONS_AGE_OUT" <<'PY'
import sys
from datetime import datetime
from pathlib import Path
sys.path.insert(0, "scripts/lib")
import safeyaml

kernel, out = Path(sys.argv[1]), Path(sys.argv[2])
data = safeyaml.mapping(kernel / "state/lessons.yaml")
lines = []
if data and data.get("lessons"):
    for x in data["lessons"]:
        status = str(x.get("status", ""))
        at = str(x.get("at") or "")[:10]
        age = ""
        try:
            age = f"{(datetime.now().astimezone() - datetime.fromisoformat(str(x.get('at')))).days}d"
        except Exception:
            pass
        flag = ""
        if status == "candidate" and safeyaml.as_int(x.get("uses"), 0) >= 3:
            flag = "  ← 久留候选（uses≥3 未确认）"
        lines.append(f"- {x.get('id')} {status} at={at} age={age} uses={x.get('uses', 0)}{flag}")
open(out, "w", encoding="utf-8").write("\n".join(lines) if lines else "(none)")
PY
else
  echo "(lessons check 未能运行，本节略)" >"$LESSONS_AGE_OUT"
fi
LESSONS_AGE_BODY="$(cat "$LESSONS_AGE_OUT")"
if [[ "$LESSONS_AGE_BODY" != "(none)" && "$LESSONS_AGE_BODY" != "(lessons check 未能运行，本节略)" ]]; then
  # WARN lines from check output go first; the roster follows.
  WARNS="$(grep '^WARN ' "$TMP/lessons-check.txt" 2>/dev/null || true)"
  if [[ -n "$WARNS" ]]; then
    LESSONS_AGE_BODY="${WARNS}

${LESSONS_AGE_BODY}"
  fi
fi

if [[ "$SIGNAL" -eq 0 ]]; then
  BODY=$(cat <<MD
# ${TITLE_DATE} evolve-review：无信号

status: archived
at: $(date -Iseconds)
source: evolve-review.sh
window: ${WINDOW}

## 结论

本窗未发现需进化的硬信号（HARD_COUNT=0，inbox 无 ≥2 同类非 ok 热标签，无超龄 draft/stale 提案）。reviews 缺口词仅作软提示，不单独抬 signal。

## 证据摘要

- HARD_COUNT=${HARD}
- inbox non-ok count=${INBOX_N}; hot_tags=${HOT}
- stale_proposals (≥${STALE_DAYS}d draft/stale)=${STALE_N}
- soft review hits (≤${REVIEW_DAYS}d, not a signal): ${REVIEW_BODY}
- capability/knowledge observation signals: cap=${CAP_SIGNAL:-no} knowledge=${KNOW_SIGNAL:-no}
- open proposals:
${OPEN_BODY}

## 能力观察（事实计数，不是信号）

冷能力与零命中编号只在这里由人读；命中与质量事实见下。

\`\`\`
$(sed -n '1,3p;/^## 从未使用/,$p' "$CAP_OUT" | head -30)
\`\`\`

## 知识线观察（编号真源的静态可达 × 运行时命中）

\`\`\`
$(sed -n '1,4p;/^## 分层归因/,$p' "$KNOW_OUT" | head -30)
\`\`\`

### 命中×效果并排

$(cat "$KNOW_EFFECT_OUT")

## 认知老化（事实，不是信号）

处置由人定：promote 需 repro，retire 需 --why。列出≠处置；活跃票相关的候选照常由人判断。

\`\`\`
${LESSONS_AGE_BODY}
\`\`\`

## 不改什么

- 不改 SKILL / schema / ledger.phase
- 本文件仅作收据；可保留或由 curator 归档
MD
)
else
  BODY=$(cat <<MD
# ${TITLE_DATE} evolve-review 草稿（待拷问）

status: draft
at: $(date -Iseconds)
source: evolve-review.sh
window: ${WINDOW}

## 信号

| 源 | 值 |
|----|----|
| HARD_COUNT | ${HARD} |
| inbox hot tags (≥2) | ${HOT} |
| inbox non-ok count | ${INBOX_N} |
| stale proposals (≥${STALE_DAYS}d) | ${STALE_N} |
| capability observation signal (nudge 候选) | ${CAP_SIGNAL:-no} |
| knowledge hit-applied FAIL (nudge 候选) | ${KNOW_SIGNAL:-no} |

## 能力观察（事实计数）

冷能力只在这里列,由人读;不是信号。质量事实引自 agent-metrics(同一数字单一计算者)。

\`\`\`
$(sed -n '1,3p;/^## 从未使用/,$p' "$CAP_OUT" | head -30)
\`\`\`

## 知识线观察（编号真源矩阵）

\`\`\`
$(sed -n '1,4p;/^## 分层归因/,$p' "$KNOW_OUT" | head -30)
\`\`\`

### 命中×效果并排

$(cat "$KNOW_EFFECT_OUT")

## 要改什么（草稿 — 须 grill 后改）

> 候选行由脚本拼装，是证据指针不是结论；人/Agent 拷问后改写。本脚本**不**自动改 Skill。

1. （候选—须 grill）hot tag 对应的 inbox 事实：
${HOT_ITEMS}
2. （候选—须 grill）audit HARD 样本（见下依据节的 HARD/WARN 行），指向哪个步骤的文案或硬规则
3. schema_version 默认不升；grill 认定契约字段变化才升
4. （候选—须 grill）认知老化节里 uses≥3 的久留候选：promote（给 repro）或 retire（给 why）

## 认知老化（事实，不是信号）

处置由人定：promote 需 repro，retire 需 --why。列出≠处置；活跃票相关的候选照常由人判断。

\`\`\`
${LESSONS_AGE_BODY}
\`\`\`

## 不改什么

- 不引入分数门禁 / LLM 自评盖章
- 不自动 land、不改 \`phase: ga\`
- 试点的中间态写在该仓 \`.idev/\`，不写进内核

## 依据

### audit-traces (window=${WINDOW})

\`\`\`
${AUDIT_SNIP:-"(no HARD/WARN lines)"}
\`\`\`

### inbox hot / items

\`\`\`json
$(python3 -c "import json; print(json.dumps(json.load(open('$TMP/inbox.json')), ensure_ascii=False, indent=2))" | head -80)
\`\`\`

### recent reviews (gap keywords)

${REVIEW_BODY}

### open proposals (not landed/archived)

${OPEN_BODY}

## schema_version

不升（除非 grill 认定契约字段变化）。

## 下一步

1. 人 / Agent 补全「要改什么」
2. 读 \`~/.cursor/skills/grilling/SKILL.md\` 拷问
3. 人说确认用语后再 land 真源 \`~/.cursor/skills/idev/\`
4. 入口台账 \`conductor_revision + 1\`，本提案标 \`landed\`
MD
)
fi

PILOT_TEXT="$(python3 - "$ROOT" "$WINDOW" <<'PY'
import json, os, subprocess, sys
root, window = sys.argv[1], sys.argv[2]
proc = subprocess.run(
    [sys.executable, os.path.join(root, "scripts/lib/product_marker.py"), "--from-install", "--depth", "2"],
    check=False,
    capture_output=True,
    text=True,
)
try:
    rows = json.loads(proc.stdout or "[]")
except json.JSONDecodeError:
    rows = []
if not isinstance(rows, list):
    rows = []
lines = []
for row in rows:
    if not isinstance(row, dict):
        continue
    repo = str(row.get("repo") or "")
    ident = str(row.get("id") or "")
    trace = os.path.join(repo, ".idev", "traces")
    hard = "0"
    if os.path.isdir(trace) and os.listdir(trace):
        env = os.environ.copy()
        env["IDEV_TRACE_DIR"] = trace
        audited = subprocess.run(
            ["bash", os.path.join(root, "scripts/audit-traces.sh"), window],
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )
        for line in (audited.stdout or "").splitlines():
            if line.startswith("HARD_COUNT="):
                hard = line.split("=", 1)[1].strip() or "0"
    lines.append("- %s HARD=%s 中间态在 `%s/.idev/`" % (ident, hard, repo))
print("\n".join(lines) if lines else "(none)")
PY
)"
PROCESS_OUT="$TMP/process.txt"
TRACES="${IDEV_TRACE_DIR:-$("${SINK[@]}" traces)}"
if ! python3 "$ROOT/scripts/process-eval.py" scan --traces "$TRACES" --window "$WINDOW" >"$PROCESS_OUT" 2>"$TMP/process.err"; then
  echo "PROCESS now= later= waste=0 unreasonable=0 scaffold_idle=0 unproven=scan-failed" >"$PROCESS_OUT"
fi
PROCESS_LATER="$(awk '/^PROCESS /{for(i=1;i<=NF;i++) if($i ~ /^later=/){sub(/^later=/,"",$i); print $i; exit}}' "$PROCESS_OUT")"
BODY="${BODY}

## 自净化发现的试点

这些仓写了 \`.idev/marker.yaml\` 且 \`marker: idev\`、\`evolve: pilot\`。内核先跑通用复盘；试点自己的 trace、提案、复盘留在该仓 \`.idev/\`，方便下次接着做。这里只记计数，不抄试点正文进内核。

${PILOT_TEXT}

## 流程机制

\`\`\`
$(cat "$PROCESS_OUT")
\`\`\`

流程机制的 later=PROPOSE 不抬 signal。要写草案再跑 process-eval.py scan --propose。草案仍须 grill 和人确认才改 Skill。
"

echo "=== evolve-review ==="
echo "HARD_COUNT=${HARD}"
echo "hot_tags=${HOT}"
echo "signal=${SIGNAL}"
echo "process_later=${PROCESS_LATER:-none}"
if [[ "$DRY" == "1" ]]; then
  echo "DRY-RUN: would write $OUT_DRAFT"
  printf '%s\n' "$BODY" | head -40
  echo "..."
  exit 0
fi
# No signal: the receipt below carries that, and a draft with nothing to
# decide is only a file the curator has to age out. 2026-11-28 wrote six in
# one day this way, each with HARD_COUNT=0 and stale drafts as the only
# "signal" — stale drafts that were themselves written the same way.
if [[ "$SIGNAL" == "0" ]]; then
  OUT_DRAFT="(none: no signal this window)"
  echo "no signal: receipt only, no draft"
else
  printf '%s\n' "$BODY" > "$OUT_DRAFT"
  echo "wrote $OUT_DRAFT"
fi
# also copy short receipt to reviews
RECEIPT="$REVIEWS/$(date +%Y%m%d)-evolve-review-receipt.md"
LATEST="$REVIEWS/evolve-review-latest.md"
mkdir -p "$REVIEWS"
cat > "$RECEIPT" << MD
# evolve-review receipt

at: $(date -Iseconds)
draft: \`${OUT_DRAFT}\`
HARD_COUNT: ${HARD}
hot_tags: ${HOT}
signal: ${SIGNAL}
MD
# stable pointer for LaunchAgent / Bot routine
cp "$RECEIPT" "$LATEST"
# also append one-line status for grepping
{
  echo "signal: ${SIGNAL}"
  echo "HARD_COUNT: ${HARD}"
  echo "hot_tags: ${HOT}"
  echo "draft: ${OUT_DRAFT}"
  echo "at: $(date -Iseconds)"
} > "$REVIEWS/evolve-review-status.env"
echo "receipt $RECEIPT"
echo "latest $LATEST"
# Fold product .idev residue after this generation. Dry-run returns above.
python3 - "$ROOT" <<'PY'
import json, subprocess, sys
root = sys.argv[1]
clean = [sys.executable, root + "/scripts/execution-clean.py", "--compact", "--apply", "--bump"]
marker = [sys.executable, root + "/scripts/lib/product_marker.py", "--from-install", "--depth", "2"]
sink = [sys.executable, root + "/scripts/lib/product_sink.py", "--print-repo"]
repos = []
session = subprocess.run(sink, check=False, capture_output=True, text=True)
session_repo = (session.stdout or "").strip()
if session_repo:
    repos.append(session_repo)
found = subprocess.run(marker, check=False, capture_output=True, text=True)
try:
    rows = json.loads(found.stdout or "[]")
except json.JSONDecodeError:
    rows = []
if isinstance(rows, list):
    for row in rows:
        if isinstance(row, dict) and row.get("repo"):
            repos.append(row["repo"])
seen = []
for repo in repos:
    if repo in seen:
        continue
    seen.append(repo)
    proc = subprocess.run(clean + ["--repo", repo], check=False)
    if proc.returncode != 0:
        sys.exit(proc.returncode)
PY
exit $?
