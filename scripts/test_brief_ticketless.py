#!/usr/bin/env python3
"""brief-complete's stage waiver for ticketless recipes (proposal
20261202-brief-stage-ticketless). A recipe with needs_ticket: false
builds no deliver.yaml, so the brief's stage is "" by contract — the
same skips_baseline() waiver verify-plan already uses. With a ticket,
or when the recipe cannot be read, stage stays required: strict on
missing evidence, lenient only on the documented contract.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import delegation  # noqa: E402

TICKETLESS_RECIPE = """schema_version: 1
id: code-review
needs_ticket: false
summary: no ticket
steps:
  - id: report
    kind: review.report
"""

TICKETED_RECIPE = """schema_version: 1
id: lite-change
summary: needs a ticket
steps:
  - id: preflight
    kind: preflight.inputs
"""


def brief_record() -> dict:
    return {
        "feature": "demo",
        "agent": "idev-reviewer",
        "kind": "review.report",
        "step": "report",
        "brief": {"ticket_home": "t", "repo": "r", "stage": "", "must_read": "m"},
        "report": {
            "status": "PASS",
            "raw": "STATUS: PASS\nEVIDENCE: /tmp/x.md\n",
        },
    }


class StageWaiver(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="idev-brief-waiver-")
        self.repo = Path(self._tmp.name)
        self.recipe = self.repo / "recipe.yaml"
        self.recipe.write_text(TICKETLESS_RECIPE, encoding="utf-8")
        self.ticket = self.repo / ".idev" / "task" / "demo"
        (self.ticket / "workflow").mkdir(parents=True)
        (self.ticket / "workflow" / "run.yaml").write_text(
            "schema_version: 1\nworkflow_id: x\nrecipe: %s\nfeature: demo\n"
            "status: running\nsteps: []\n" % self.recipe,
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def check(self) -> str:
        return delegation.run_checks(brief_record(), self.repo)["brief-complete"]

    def test_ticketless_recipe_waives_stage(self) -> None:
        self.assertEqual(self.check(), "PASS")

    def test_ticketed_recipe_still_requires_stage(self) -> None:
        self.recipe.write_text(TICKETED_RECIPE, encoding="utf-8")
        self.assertIn("FAIL", self.check())

    def test_unreadable_recipe_still_requires_stage(self) -> None:
        (self.ticket / "workflow" / "run.yaml").write_text(
            "schema_version: 1\nworkflow_id: x\nfeature: demo\n"
            "status: running\nsteps: []\n",
            encoding="utf-8",
        )
        self.assertIn("FAIL", self.check())

    def test_existing_baseline_still_requires_stage(self) -> None:
        (self.ticket / "baseline.yaml").write_text("goal: x\n", encoding="utf-8")
        self.assertIn("FAIL", self.check())


if __name__ == "__main__":
    unittest.main()
