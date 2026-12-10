#!/usr/bin/env python3
"""efficiency-review.py: what counts as slow, as repeated, and as done again.

The loop runs unattended every day and a draft proposal is written from its
output, so a wrong reading would turn into a wrong optimization without
anyone noticing. These cases pin the readings that were wrong on the way:

- a test file is counted by its path, once per command, not by command text
- a command that only mentions a spec file in prose is still a test run
- an attempt numbered 2 or more is work done again only when it was sent
  back for a check that did not pass; a sibling shard is not
- delegation records are counted inside the window only

    python3 scripts/test_efficiency_review.py
"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "lib"))

_spec = importlib.util.spec_from_file_location("er", HERE / "efficiency-review.py")
ER = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ER)

NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)


def write_record(path: Path, kind: str, attempt: int, started: datetime, prior: str = "", checks: dict | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "schema_version": 1, "feature": "demo", "step": "report", "kind": kind,
        "agent": "idev-reviewer", "attempt": attempt,
        "started_at": started.isoformat(), "finished_at": (started + timedelta(minutes=5)).isoformat(),
        "at": started.isoformat(),
        "brief": {"ticket_home": "t", "repo": "r", "stage": "code", "must_read": "m", "prior_failure": prior},
        "report": {"status": "PASS", "raw": "STATUS: PASS\nEVIDENCE: a.md\n"},
        "checks": checks or {"brief-complete": "PASS"},
    }), encoding="utf-8")


class Targets(unittest.TestCase):
    def test_a_test_file_is_counted_by_path_once_per_command(self) -> None:
        cmd = "cd /a/b && node src/service/x.spec.cjs && node src/service/x.spec.cjs"
        self.assertEqual(ER._test_files(cmd), ["src/service/x.spec.cjs"])

    def test_the_cd_and_variables_in_front_do_not_hide_the_target(self) -> None:
        # The path is behind a variable, so only its last two segments are known.
        cmd = "J=/a/b; cd $J; grep -n x $J/y.spec.cjs; node $J/y.spec.cjs | head"
        self.assertEqual(len(ER._test_files(cmd)), 1)
        self.assertTrue(ER._test_files(cmd)[0].endswith("/y.spec.cjs"))

    def test_a_heredoc_body_is_not_a_command(self) -> None:
        cmd = "python3 - <<'EOF'\nimport json\nd = json.load(open('x.py'))\nEOF"
        self.assertEqual(ER._test_files(cmd), [])

    def test_entry_points_are_counted_once_each(self) -> None:
        cmd = "W=scripts/workflow.py; python3 $W --repo /r next; mvn -q test; mvn -q compile"
        self.assertEqual(sorted(ER._entries(cmd)), ["mvn", "workflow.py next"])
        self.assertEqual(ER._entries("python3 $W status"), [])  # $W unset in this command
        self.assertEqual(sorted(ER._entries("python3 scripts/workflow.py --repo /r status; go test ./...")),
                         ["go test", "workflow.py status"])

    def test_workflow_subcommand_after_options_and_their_values(self) -> None:
        self.assertEqual(ER._entries("python3 scripts/workflow.py --repo /x/y land report --feature f"), ["workflow.py land"])


class DoneAgain(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve() / "one"
        self.base = self.repo / ".idev" / "task" / "demo" / "workflow" / "delegations" / "R1"

    def run_it(self, cutoff: datetime) -> dict:
        return ER.delegations([self.repo], cutoff)

    def test_a_sibling_shard_is_not_work_done_again(self) -> None:
        write_record(self.base / "report-1.yaml", "review.report", 1, NOW)
        write_record(self.base / "report-a-2.yaml", "review.report", 2, NOW + timedelta(minutes=1),
                     prior="PASS — shard kafka-manager already recorded. This is shard kafka-server, not a retry.")
        found = self.run_it(NOW - timedelta(days=1))
        self.assertEqual(found["kinds"][0]["n"], 2)
        self.assertEqual(found["kinds"][0]["retries"], 0)

    def test_sent_back_for_a_failed_check_is_work_done_again(self) -> None:
        write_record(self.base / "report-1.yaml", "review.report", 1, NOW)
        write_record(self.base / "report-2.yaml", "review.report", 2, NOW + timedelta(minutes=1),
                     prior="上次 STATUS=DONE,但有 3 项检查未过,这些是本次必须修掉的: assumption-declared=FAIL")
        found = self.run_it(NOW - timedelta(days=1))
        self.assertEqual(found["kinds"][0]["retries"], 1)
        self.assertEqual(found["retries"], 1)

    def test_a_first_attempt_that_failed_its_checks_is_not_done_again(self) -> None:
        # It is a failed record; the doing again is the next attempt, if any.
        write_record(self.base / "report-1.yaml", "review.report", 1, NOW, checks={"facts-first": "FAIL: no source"})
        found = self.run_it(NOW - timedelta(days=1))
        self.assertEqual((found["kinds"][0]["retries"], found["kinds"][0]["failed_checks"]), (0, 1))

    def test_records_from_before_the_window_are_left_out(self) -> None:
        write_record(self.base / "report-1.yaml", "review.report", 1, NOW - timedelta(days=3))
        write_record(self.base / "plan-1.yaml", "verify.plan", 1, NOW)
        found = self.run_it(NOW - timedelta(days=1))
        self.assertEqual([row["kind"] for row in found["kinds"]], ["verify.plan"])


class Compare(unittest.TestCase):
    def test_compare_says_whether_a_number_moved_and_never_why(self) -> None:
        earlier = {"slow": {"model_s": 600.0, "foreground_sleep_s": 120.0, "tool_wait_s": 1.0, "long_steps_s": 1.0,
                    "tools_per_message": 1.3}, "delegations": {"retries": 4}}
        found = {"slow": {"model_s": 300.0, "foreground_sleep_s": 30.0, "tool_wait_s": 1.0, "long_steps_s": 1.0,
                 "tools_per_message": 1.5}, "delegations": {"retries": 4}}
        # compare(found, earlier) prints "earlier -> found".
        text = "\n".join(ER.compare(found, earlier))
        self.assertIn("model time                   10.0 ->      5.0 min", text)
        self.assertIn("foreground sleep              2.0 ->      0.5 min", text)
        self.assertRegex(text, r"(?m)^tools per message +1\.\d0 -> +1\.\d0$")
        self.assertIn("raw totals move with how much work was done", text)
        self.assertNotIn("improved", text)

    def test_compare_with_nothing_to_compare_against_says_nothing(self) -> None:
        self.assertEqual(ER.compare({"slow": {}, "delegations": {}}, {"slow": {}, "delegations": {}}),
                         ["raw totals move with how much work was done; read them beside sessions and records"])


if __name__ == "__main__":
    unittest.main()
