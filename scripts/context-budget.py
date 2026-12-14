#!/usr/bin/env python3
"""Context budget: assemble a compaction checkpoint, then audit what it kept.

Codex's ContextManager does three things idev did not do mechanically:

1. On compaction it keeps a replacement history made of host-owned facts
   (goal, baseline, open work, prior failures) rather than the whole window.
2. It records which items are retained across windows and which are dropped.
3. It fires PreCompact/PostCompact hooks, and a fresh window starts from
   the assembled facts instead of a free-form summary.

idev already has the stores those facts live in (deliver.yaml, baseline.yaml,
run.yaml, verify/plan.yaml, review.md, delegation records). resume.yaml
points at them, but nothing checked that the pointer bundle actually carries
every load-bearing fact. A session that compacts without the sealed baseline
revision or an open FAIL can keep working on the wrong ruler and never notice.

This script is assembly, not summarization: every field is copied or pointed
at, never generated. Missing sources are named, not invented. It is a
read/assemble tool, not a gate: `audit` exits 1 only when a stored source and
the checkpoint disagree, and running it is always explicit.

    context-budget.py assemble --feature F [--repo R]   # write checkpoint.yaml
    context-budget.py audit --feature F [--repo R]      # check it against stores
    context-budget.py show --feature F [--repo R]       # print the checkpoint

The checkpoint lives at <ticket>/workflow/checkpoint.yaml.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import doc_home  # noqa: E402
import safeyaml  # noqa: E402

CHECKPOINT = "workflow/checkpoint.yaml"
SCHEMA_VERSION = 1

# Facts a fresh window cannot rediscover cheaply, or can only rediscover by
# rereading the ticket. Each entry names where it comes from so `audit` can
# tell "source absent" (fine) from "source present, checkpoint lost it" (not).
REQUIRED = (
    ("baseline_revision", "baseline.yaml"),
    ("goal", "baseline.yaml"),
    ("stage", "deliver.yaml"),
    ("open_steps", "run.yaml"),
    ("prior_failures", "delegations"),
    ("open_findings", "review.md"),
    ("unproven_cases", "verify/plan.yaml"),
)

FINDING = re.compile(r"(?m)^#{2,4}\s+I\d+\s+(待签收|已签收|已解决|已驳回)\b")
DONE = frozenset({"已解决", "已驳回"})


def feature_of(args) -> tuple[Path, str, dict]:
    repo = Path(args.repo).expanduser().resolve()
    feature = args.feature.strip()
    if not feature:
        raise SystemExit("FAIL --feature is required")
    return repo, feature, doc_home.homes(repo, feature)


def mapping(path: Path) -> dict:
    if not path.is_file():
        return {}
    return safeyaml.mapping(path) or {}


def review_path(homes: dict) -> Path:
    """review.md is an intermediate, so it lives in the work home."""
    return Path(homes["work"]) / "review.md"


def open_findings(text: str) -> list[str]:
    out = []
    for match in FINDING.finditer(text or ""):
        if match.group(1) not in DONE:
            out.append(match.group(0).lstrip("# ").strip())
    return out


def baseline_facts(homes: dict) -> dict:
    data = mapping(Path(homes["task"]) / "baseline.yaml")
    facts = {}
    if "revision" in data:
        facts["baseline_revision"] = data.get("revision")
    goal = str(data.get("goal") or "").strip()
    if goal:
        facts["goal"] = goal
    non_goal = str(data.get("non_goal") or "").strip()
    if non_goal:
        facts["non_goal"] = non_goal
    items = data.get("items") or []
    musts = [
        str(item.get("must") or "").strip()
        for item in items
        if isinstance(item, dict) and str(item.get("must") or "").strip()
    ]
    if musts:
        facts["baseline_items"] = musts
    return facts


def deliver_facts(homes: dict) -> dict:
    data = mapping(Path(homes["task"]) / "deliver.yaml")
    stage = str(data.get("stage") or "").strip()
    out = {}
    if stage:
        out["stage"] = stage
    if "baseline_revision" in data:
        out.setdefault("baseline_revision", data.get("baseline_revision"))
    return out


def run_facts(homes: dict) -> dict:
    path = Path(homes["task"]) / "workflow" / "run.yaml"
    data = mapping(path)
    steps = data.get("steps") or []
    open_ids = [
        str(step.get("id")) for step in steps
        if isinstance(step, dict) and not step.get("status")
    ]
    done = sum(1 for step in steps if isinstance(step, dict) and step.get("status"))
    out = {"open_steps": open_ids, "progress": "closed=%d/%d" % (done, len(steps))}
    if data.get("run_id"):
        out["run_id"] = str(data["run_id"])
    return out


def plan_facts(homes: dict) -> dict:
    data = mapping(Path(homes["task"]) / "verify" / "plan.yaml")
    cases = data.get("cases") or []
    unproven = [
        str(case.get("id") or "")
        for case in cases
        if isinstance(case, dict) and str(case.get("status") or "") in ("UNPROVEN", "FAIL")
    ]
    out = {"unproven_cases": [case for case in unproven if case]}
    if "baseline_revision" in data:
        out.setdefault("baseline_revision", data.get("baseline_revision"))
    return out


def review_facts(homes: dict) -> dict:
    path = review_path(homes)
    if not path.is_file():
        return {}
    return {"open_findings": open_findings(path.read_text(encoding="utf-8", errors="replace"))}


def collect(homes: dict) -> dict:
    facts: dict = {}
    facts.update(baseline_facts(homes))
    facts.update(deliver_facts(homes))
    facts.update(run_facts(homes))
    facts.update(plan_facts(homes))
    facts.update(review_facts(homes))
    return facts


def assemble(homes: dict) -> dict:
    facts = collect(homes)
    retained = []
    for key, source in REQUIRED:
        if key not in facts:
            continue
        retained.append({"fact": key, "source": source})
    dropped = [key for key in facts if key not in {row["fact"] for row in retained}]
    return {
        "schema_version": SCHEMA_VERSION,
        "feature": Path(homes["task"]).name,
        "facts": facts,
        "retained": retained,
        "dropped": sorted(dropped),
        # Not a summary: the note says the body stayed on disk.
        "note": "facts are copied; anything not listed stays in its source file",
    }


def write(checkpoint: Path, bundle: dict) -> None:
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_text(
        safeyaml.dump(bundle), encoding="utf-8",
    )


def load(checkpoint: Path) -> dict:
    return mapping(checkpoint)


def audit(homes: dict) -> list[str]:
    """Reasons the checkpoint no longer matches the stores. Empty is good."""
    checkpoint = Path(homes["task"]) / CHECKPOINT
    bundle = load(checkpoint)
    if not bundle:
        return ["no checkpoint at %s (run assemble first)" % checkpoint]
    stored = bundle.get("facts") or {}
    live = collect(homes)
    problems = []
    for key, source in REQUIRED:
        if key in live and key not in stored:
            problems.append("%s missing: %s has it, checkpoint dropped it" % (key, source))
        elif key in live and live[key] != stored.get(key):
            problems.append("%s stale: %s changed since checkpoint" % (key, source))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("assemble", "audit", "show"))
    parser.add_argument("--feature", required=True)
    parser.add_argument("--repo", default=".")
    args = parser.parse_args(argv)
    _, _, homes = feature_of(args)
    checkpoint = Path(homes["task"]) / CHECKPOINT
    if args.command == "assemble":
        write(checkpoint, assemble(homes))
        print("wrote %s" % checkpoint)
        return 0
    if args.command == "show":
        print(safeyaml.dump(assemble(homes)))
        return 0
    problems = audit(homes)
    if problems:
        for problem in problems:
            print("FAIL " + problem)
        return 1
    print("OK checkpoint")
    return 0


if __name__ == "__main__":
    sys.exit(main())
