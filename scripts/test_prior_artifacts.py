#!/usr/bin/env python3
"""prior-artifacts for review.fix attempt>1 (book distill AG16, proposal
20261227-agentic-design-patterns-gaps). A retry that never saw the previous
round's record fixes an error summary, not the failure scene — so attempt>1
must point at where the scene lives. prior_failure already carries the
conclusion (one line, enforced at write time); PRIOR_ARTIFACTS carries the
path. Attempt 1 answers 无 and passes: there is no previous scene.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lib"))
sys.path.insert(0, str(HERE))
import delegation  # noqa: E402


def fix_record(attempt: int, prior_artifacts: str) -> dict:
    raw = (
        "STATUS: PASS\n"
        "EVIDENCE: docs/task/demo/review.md\n"
        "RED_FIRST: docs/task/demo/logs/red.log\n"
        f"PRIOR_ARTIFACTS: {prior_artifacts}\n"
    )
    return {
        "feature": "demo",
        "agent": "idev-coder",
        "kind": "review.fix",
        "step": "fix",
        "attempt": attempt,
        "brief": {"ticket_home": "t", "repo": "r", "stage": "code", "must_read": "m"},
        "report": {"status": "PASS", "raw": raw},
    }


class PriorArtifacts(unittest.TestCase):
    def check(self, record: dict) -> str:
        return delegation.run_checks(record, None).get("prior-artifacts", "absent")

    def test_first_attempt_passes_without_prior_artifacts(self) -> None:
        # attempt 1: 「无」 is the honest answer, no previous scene exists.
        self.assertEqual(self.check(fix_record(1, "无")), "PASS")

    def test_retry_without_prior_artifacts_fails(self) -> None:
        # The red case: attempt 2 pointing nowhere.
        self.assertTrue(self.check(fix_record(2, "无")).startswith("FAIL"))
        self.assertTrue(self.check(fix_record(2, "")).startswith("FAIL"))

    def test_retry_with_path_passes(self) -> None:
        self.assertEqual(
            self.check(fix_record(2, "docs/task/demo/workflow/delegations/r1/fix-1.yaml")),
            "PASS",
        )

    def test_other_kinds_are_not_checked(self) -> None:
        rec = fix_record(2, "docs/task/demo/review.md")
        rec["kind"] = "deliver.code_pass"
        self.assertEqual(self.check(rec), "absent")


if __name__ == "__main__":
    unittest.main()

class BriefRefs(unittest.TestCase):
    """AG21: refs is optional, but a declared path must open (WARN, not FAIL —
    an unreachable doc is a question for the conductor, not a gate)."""

    def check(self, refs: list | None) -> str:
        rec = fix_record(1, "无")
        rec["kind"] = "deliver.code_pass"
        rec["report"]["raw"] = "STATUS: PASS\nEVIDENCE: /tmp/x.md\n"
        if refs is not None:
            rec["brief"]["refs"] = refs
        return delegation.run_checks(rec, None).get("brief-refs", "absent")

    def test_absent_refs_are_silent(self) -> None:
        self.assertEqual(self.check(None), "absent")
        self.assertEqual(self.check([]), "absent")

    def test_existing_path_passes(self) -> None:
        self.assertEqual(self.check(["/tmp"]), "PASS")

    def test_missing_path_warns(self) -> None:
        out = self.check(["docs/no/such/thing.md"])
        self.assertTrue(out.startswith("WARN"), out)


if __name__ == "__main__":
    unittest.main()
