#!/usr/bin/env python3
"""context-budget assembles stored facts; audit only names drift.

The contract is deliberately narrow: the checkpoint copies facts that
already exist in ticket YAML or review.md, and audit compares those two.
It never generates prose and never fails because a source is absent — an
early-stage ticket has no plan.yaml yet, and that is not drift.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "context-budget.py"


def run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True, text=True, timeout=30,
    )


class ContextBudget(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="idev-ctx-budget-")
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name).resolve()
        self.ticket = self.repo / ".idev" / "task" / "demo"
        (self.ticket / "workflow").mkdir(parents=True)
        (self.ticket / "verify").mkdir(parents=True)

    def write(self, name: str, body: str) -> None:
        path = self.ticket / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")

    def cmd(self, *extra: str) -> tuple[int, str]:
        done = run([*extra, "--feature", "demo", "--repo", str(self.repo)])
        return done.returncode, done.stdout + done.stderr

    def test_assemble_copies_baseline_stage_and_open_steps(self) -> None:
        self.write("baseline.yaml", "revision: 3\ngoal: keep the ruler\nitems:\n  - must: B1\n")
        self.write("deliver.yaml", "stage: code\nbaseline_revision: 3\n")
        self.write("workflow/run.yaml", "run_id: r1\nsteps:\n  - id: a\n  - id: b\n    status: PASS\n")
        rc, out = self.cmd("assemble")
        self.assertEqual(rc, 0, out)
        rc, out = self.cmd("show")
        self.assertEqual(rc, 0, out)
        self.assertIn("baseline_revision: 3", out)
        self.assertIn("stage: code", out)
        self.assertIn("- a", out)
        self.assertNotIn("- b\n", out)

    def test_audit_flags_a_dropped_or_stale_fact(self) -> None:
        self.write("baseline.yaml", "revision: 1\ngoal: g\n")
        self.write("deliver.yaml", "stage: code\n")
        self.assertEqual(self.cmd("assemble")[0], 0)
        self.write("baseline.yaml", "revision: 2\ngoal: g\n")
        rc, out = self.cmd("audit")
        self.assertEqual(rc, 1, out)
        self.assertIn("baseline_revision stale", out)

    def test_absent_source_is_not_drift(self) -> None:
        self.write("deliver.yaml", "stage: req-review\n")
        self.assertEqual(self.cmd("assemble")[0], 0)
        rc, out = self.cmd("audit")
        self.assertEqual(rc, 0, out)
        self.assertIn("OK checkpoint", out)

    def test_open_findings_and_unproven_cases_are_retained(self) -> None:
        self.write("review.md", "### I1 待签收\nbody\n### I2 已解决\nbody\n")
        self.write("verify/plan.yaml", "cases:\n  - id: c1\n    status: UNPROVEN\n  - id: c2\n    status: PASS\n")
        self.assertEqual(self.cmd("assemble")[0], 0)
        rc, out = self.cmd("show")
        self.assertEqual(rc, 0, out)
        self.assertIn("- I1 待签收", out)
        self.assertIn("- c1", out)
        self.assertNotIn("- c2", out)
        self.assertNotIn("- I2", out)




class TraceWiring(unittest.TestCase):
    """trace prints CHECKPOINT only when a checkpoint was actually written."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="idev-ctx-budget-")
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name).resolve()
        self.ticket = self.repo / ".idev" / "task" / "demo"
        (self.ticket / "workflow").mkdir(parents=True)

    def test_context_line_names_the_checkpoint_script(self) -> None:
        sys.path.insert(0, str(HERE))
        import trace  # noqa: E402

        self.assertIn("context-budget.py", trace.context_line(245_000, 12))

    def test_checkpoint_assembles_for_a_real_ticket(self) -> None:
        sys.path.insert(0, str(HERE))
        import trace  # noqa: E402

        (self.ticket / "baseline.yaml").write_text("revision: 1\ngoal: g\n", encoding="utf-8")
        line = trace.checkpoint_line("demo", self.repo)
        self.assertIn("CHECKPOINT", line)
        self.assertTrue((self.ticket / "workflow" / "checkpoint.yaml").is_file(), line)

    def test_no_checkpoint_line_without_feature_or_repo(self) -> None:
        sys.path.insert(0, str(HERE))
        import trace  # noqa: E402

        self.assertEqual(trace.checkpoint_line("-", Path(".")), "")
        self.assertEqual(trace.checkpoint_line("demo", None), "")


class StageHandoffCheckpoint(unittest.TestCase):
    """A stage flip is a fresh-window boundary: it must leave a checkpoint.

    Drives the real append path so the wiring is what the test pins, not just
    the helper.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="idev-ctx-hop-")
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name).resolve()
        subprocess.run(["git", "init", "-q", "."], cwd=self.repo, check=True, capture_output=True)
        self.ticket = self.repo / ".idev" / "task" / "demo"
        (self.ticket / "workflow").mkdir(parents=True)
        (self.ticket / "deliver.yaml").write_text("stage: code\n", encoding="utf-8")
        (self.ticket / "baseline.yaml").write_text("revision: 4\ngoal: g\n", encoding="utf-8")
        self._cwd = Path.cwd()
        import os

        os.chdir(self.repo)
        self.addCleanup(os.chdir, self._cwd)

    def append(self, stage: str) -> tuple[int, str]:
        body = (
            "schema_version: 2\n"
            "at: 2026-12-15T10:00:00+08:00\n"
            "feature: demo\n"
            "intent: advance\n"
            "route:\n"
            "  scenario: S8\n"
            "  module: deliver\n"
            "  stage: %s\n"
            "  why: test\n"
            "invoke:\n"
            "  trigger: continue\n"
            "  matched: S8\n"
            "thinking:\n"
            "  summary: one line\n"
            "calls: []\n" % stage
        )
        import os
        env = dict(os.environ, IDEV_NO_SESSION_PROBE="1")
        done = subprocess.run(
            [sys.executable, str(HERE / "trace.py"), "append"],
            input=body, capture_output=True, text=True, env=env, check=False,
        )
        return done.returncode, done.stdout + done.stderr

    def test_stage_flip_assembles_a_checkpoint(self) -> None:
        self.assertEqual(self.append("code")[0], 0)
        rc, out = self.append("test")
        self.assertEqual(rc, 0, out)
        self.assertIn("STAGE_HANDOFF code→test", out)
        self.assertIn("CHECKPOINT", out)
        checkpoint = self.ticket / "workflow" / "checkpoint.yaml"
        self.assertTrue(checkpoint.is_file(), out)
        self.assertIn("baseline_revision: 4", checkpoint.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
