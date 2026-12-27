#!/usr/bin/env python3
"""Harvest real delegation records into decision-calibration cases.

Not a gate. The calibration lane (evals/decision/) needs a labeled
corpus, and hand-writing gray-zone cases does not scale. The repo tree
already holds the ground truth: every <product>/.idev/task/**/workflow/
delegations/<step>-<attempt>.yaml carries the brief and the report the
gates will see, plus the status a person or the checks ultimately
accepted.

Harvesting rule — the label is conservative by design:
  - report.status == PASS and evidence path exists → "answered"
    (the report was accepted as answering its brief).
  - report.status == BLOCKED → "insufficient" is tempting but WRONG to
    auto-assert: BLOCKED often answers the brief by explaining why the
    work could not start. BLOCKED records are skipped, not labeled.
  - FAIL → skipped too: a FAIL can be a perfectly-answered brief
    (the check genuinely failed) — FAIL is about the work, not the
    answer's relevance.
  - attempt > 1 records whose prior_failure explains a re-ask are the
    closest thing to an "answered_wrong_thing" signal we have, but
    only when prior_failure names content irrelevance; that judgment
    stays human. The harvester emits them as `--review` candidates
    with expected left blank.

State text is assembled exactly the way gate.go does (brief block,
report block, truncation) — a corpus built from any other shape would
calibrate a different gate.

Usage:
  python3 scripts/harvest_decision_cases.py [--root DIR]... [--out DIR]
      [--review] [--limit N]

  --root   product checkout roots to scan (default: ~/go/src/coding.jd.com)
  --out    case output dir (default: evals/decision/cases)
  --review emit attempt>1 / prior_failure candidates for human labeling
  --limit  max records per run
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import safeyaml  # noqa: E402

# Recomputing gate.go's exact state text needs raw safe_dump with
# sort_keys=True — the literal brief block the Go gate hashes. safeyaml.dump
# is the ledger dialect (sort_keys=False); using it here would calibrate a
# different gate. The records themselves are mappings and go through
# safeyaml; only this byte-parity dump stays on safe_dump.
import yaml  # noqa: E402

HARVEST_TAG = "harvested"  # case files carry provenance, never lose it


def as_state(brief_yaml: dict, report_raw: str, max_chars: int = 4000) -> str:
    """The state exactly as decision/gate.go CheckReport builds it:
    brief block, report block, same truncation budget. Any other shape
    calibrates a different gate."""
    brief_text = yaml.safe_dump(brief_yaml, allow_unicode=True, sort_keys=True)
    state = f"== 委派 brief ==\n{brief_text}\n\n== 回报原文 ==\n{report_raw}"
    if len(state) <= max_chars:
        return state
    return state[:max_chars] + "…(截断)"


def slug(text: str) -> str:
    keep = "".join(c if c.isalnum() else "-" for c in text.lower())
    return "-".join(p for p in keep.split("-") if p)[:60]


def harvest(root: Path) -> list[dict]:
    """rglob over every product checkout under root — .idev sits at
    repo depth 1 here (joypaas) but depth 2 elsewhere (kafka-project/
    kafka-openapi), so no fixed-depth glob covers them. The repo name
    (first path segment after root) rides along for case naming: the
    scan root names nothing, the product does."""
    records = []
    for taskdir in sorted(root.rglob(".idev/task")):
        repo = taskdir.relative_to(root).parts[0]
        for rec_path in sorted(taskdir.glob("*/workflow/delegations/*.yaml")):
            data = safeyaml.mapping(rec_path)
            if data is None:
                # A delegation record that will not parse is a skip; one
                # broken record must not lose the other nineteen.
                print(f"SKIP (parse) {rec_path}", file=sys.stderr)
                continue
            rec = data
            brief = rec.get("brief") or {}
            report = rec.get("report") or {}
            raw = report.get("raw") or ""
            if not isinstance(brief, dict) or not raw:
                continue
            records.append({
                "path": rec_path,
                "repo": repo,
                "feature": rec.get("feature", "?"),
                "step": rec.get("step", "?"),
                "attempt": rec.get("attempt", 1),
                "prior_failure": (brief.get("prior_failure") or "").strip(),
                "status": report.get("status", ""),
                "evidence": report.get("evidence", ""),
                "state": as_state(brief, raw),
            })
    return records


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", action="append", default=[])
    ap.add_argument("--out", default="evals/decision/cases")
    ap.add_argument("--review", action="store_true",
                    help="also emit unlabeled candidates for human review")
    ap.add_argument("--limit", type=int, default=100)
    args = ap.parse_args()

    roots = [Path(r) for r in args.root] or [Path.home() / "go/src/coding.jd.com"]
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    written, candidates, skipped = 0, 0, 0
    # Dedup on the case name across both write paths — a record can be
    # both a label candidate and a review candidate; the label wins.
    seen = {p.stem for p in out_dir.glob("*.json")}
    seen |= {p.stem[:-len(".REVIEW")] for p in out_dir.glob("*.REVIEW.json")}
    for root in roots:
        for rec in harvest(root):
            if written >= args.limit and candidates >= args.limit:
                break
            name = f"harvest-{slug(rec['repo'])}-{rec['feature']}-{rec['step']}-{rec['attempt']}"
            if name in seen:
                continue
            # Labeling rule: only PASS with existing evidence is safe to
            # call "answered". Everything else needs a person.
            label = None
            if str(rec["status"]).upper() == "PASS" and rec["evidence"] and Path(rec["evidence"]).exists():
                label = "answered"
            if label:
                case = {
                    "point": "report",
                    "state": rec["state"],
                    "expected": label,
                    "why": f"harvested from {rec['path']} (status=PASS, evidence exists)",
                    HARVEST_TAG: str(rec["path"]),
                }
                (out_dir / f"{name}.json").write_text(
                    __import__("json").dumps(case, ensure_ascii=False, indent=2) + "\n")
                written += 1
                seen.add(name)
            elif (isinstance(rec["attempt"], int) and rec["attempt"] > 1) or rec["prior_failure"] or str(rec["status"]).upper() in ("FAIL", "BLOCKED", ""):
                # Re-asks and non-PASS reports: the natural pool for
                # answered_wrong_thing / insufficient labels — but a
                # FAIL can answer its brief perfectly (the work failed,
                # the report is on-point), so only a person who reads
                # the raw text may label. Emitted for --review.
                cand = {
                    "point": "report",
                    "state": rec["state"],
                    "expected": "",
                    "why": "REVIEW: prior_failure context — label answered_wrong_thing only if the prior round answered a different question",
                    "prior_failure": rec["prior_failure"][:500],
                    HARVEST_TAG: str(rec["path"]),
                }
                (out_dir / f"{name}.REVIEW.json").write_text(
                    __import__("json").dumps(cand, ensure_ascii=False, indent=2) + "\n")
                candidates += 1
            else:
                skipped += 1
    print(f"harvest: {written} answered cases, {candidates} review candidates, {skipped} unlabeled skips → {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
