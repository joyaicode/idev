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


class Retrieval(unittest.TestCase):
    """A knowledge round is counted from the command that ran it."""

    def _searches(self, *commands: str) -> dict:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        project = Path(tmp.name) / "projects" / "-Users-x-one"
        project.mkdir(parents=True)
        rows = []
        for i, command in enumerate(commands):
            rows.append(json.dumps({"message": {"role": "assistant", "content": [
                {"type": "tool_use", "name": "Bash", "id": "t%d" % i, "input": {"command": command}}]}}))
        (project / "s1.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
        old_glob = ER.glob.glob
        ER.glob.glob = lambda pattern, recursive=False: [str(project / "s1.jsonl")]
        self.addCleanup(setattr, ER.glob, "glob", old_glob)
        return ER.retrieval(NOW - timedelta(days=1))

    def test_a_search_is_a_round_and_a_read_is_not(self) -> None:
        found = self._searches(
            "python3 /k/scripts/knowledge.py search --repo /Users/x/go/src/one --query \"缓存失效\"",
            "python3 /k/scripts/knowledge.py read --repo /Users/x/go/src/one --id a.md:1234",
        )
        self.assertEqual((found["searches"], found["reads"]), (1, 1))
        self.assertEqual(found["by_repo"], [{"repo": "one", "rounds": 1, "reads": 1}])

    def test_three_chained_searches_count_as_three_rounds(self) -> None:
        found = self._searches(
            "cd /Users/x/go/src/one && python3 /k/scripts/knowledge.py search --repo . --query a; "
            "python3 /k/scripts/knowledge.py search --repo . --query b; "
            "python3 /k/scripts/knowledge.py search --repo . --query c",
        )
        self.assertEqual((found["searches"], found["by_repo"][0]["repo"]), (3, "one"))

    def test_a_repo_given_as_a_variable_is_named_from_an_assignment_in_the_command(self) -> None:
        # `--repo $REPO` says nothing on its face; a `REPO=/path` earlier in
        # the same command does. The host records no working directory per call.
        found = self._searches('REPO=/Users/x/go/src/one; python3 /k/scripts/knowledge.py search --repo "$REPO" --query a')
        self.assertEqual(found["by_repo"], [{"repo": "one", "rounds": 1, "reads": 0}])
        # A cd before the call names a `--repo .`.
        found = self._searches("cd /Users/x/go/src/two && python3 /k/scripts/knowledge.py search --repo . --query a")
        self.assertEqual(found["by_repo"], [{"repo": "two", "rounds": 1, "reads": 0}])
        # A variable set in an earlier call cannot be seen: counted, unnamed.
        found = self._searches("python3 /k/scripts/knowledge.py search --repo $REPO --query a")
        self.assertEqual((found["searches"], found["by_repo"][0]["repo"]), (1, "-"))

    def test_mentions_are_not_rounds(self) -> None:
        # grep, a heredoc body, an echo and a git diff only mention the script.
        found = self._searches(
            "grep -rn knowledge.py scripts/",
            "cat > /tmp/p.py <<'PY'\n# knowledge.py search\nPY",
            "echo knowledge.py search --repo x",
            "git diff -- scripts/knowledge.py",
            # A command quoted inside a pasted script did not run in a shell.
            "python3 - <<'PY'\ncmd = \"cd /x && python3 /k/scripts/knowledge.py search --repo . --query a\"\n"
            "print(cmd)\nPY",
            "cat > /tmp/t.txt <<EOF\npython3 /k/scripts/knowledge.py search --repo x --query a\nEOF",
        )
        self.assertEqual(found["searches"], 0)

    def test_compare_reports_the_searches(self) -> None:
        earlier = {"slow": {}, "delegations": {}, "retrieval": {"searches": 6}}
        found = {"slow": {}, "delegations": {}, "retrieval": {"searches": 21}}
        self.assertIn("knowledge searches              6 ->       21", ER.compare(found, earlier))


class Signals(unittest.TestCase):
    """The retrieval signals: a review that searched nothing, or searched too little."""

    def _now(self, searches: int, reviewed: int) -> dict:
        row = {"kind": "review.report", "n": reviewed, "p50_s": 1.0, "max_s": 1.0, "total_s": 1.0,
               "retries": 0, "failed_checks": 0}
        return {"slow": {"foreground_sleep_s": 0.0, "long_steps": 0, "long_steps_s": 0.0, "model_s": 100.0},
                "repeated": {"test_runs": 0, "tests": []},
                "conductor": {"turns": 3, "asks": 0, "gate_request": 0, "terminal": 0},
                "delegations": {"kinds": [row] if reviewed else []},
                "retrieval": {"searches": searches, "reads": 0, "by_repo": []}}

    def test_no_search_beside_reviews_is_a_signal(self) -> None:
        self.assertTrue(any(h.startswith("no-retrieval:") for h in ER.signals(self._now(0, 4))))

    def test_three_rounds_per_record_is_not_a_signal(self) -> None:
        # Each lens owes at least three rounds, so four records and twelve
        # searches is exactly the floor, and the floor is not a finding.
        hits = ER.signals(self._now(12, 4))
        self.assertFalse([h for h in hits if "retrieval" in h], hits)

    def test_few_searches_beside_reviews_is_a_signal(self) -> None:
        # Four records and eleven searches: above zero (so not no-retrieval),
        # below three per record (twelve).
        self.assertFalse(any(h.startswith("no-retrieval:") for h in ER.signals(self._now(11, 4))))
        hits = ER.signals(self._now(11, 4))
        self.assertTrue(any(h.startswith("few-retrieval:") for h in hits), hits)

    def test_no_reviews_makes_no_retrieval_signal(self) -> None:
        # A day with no review records has nothing to compare the searches with.
        self.assertFalse([h for h in ER.signals(self._now(0, 0)) if "retrieval" in h])

    def test_the_older_signals_are_unchanged(self) -> None:
        now = self._now(12, 4)
        now["slow"]["foreground_sleep_s"] = 300.0
        self.assertTrue(any(h.startswith("foreground-sleep: 5 min") for h in ER.signals(now)))
        earlier = {"slow": {"foreground_sleep_s": 600.0}, "delegations": {}}
        # 300s is not below half of 600s, so this is neither improved nor regressed.
        hits = ER.signals(now, earlier)
        self.assertFalse([h for h in hits if h.startswith(("improved:", "regressed:"))], hits)
        now["slow"]["foreground_sleep_s"] = 200.0
        hits = ER.signals(now, earlier)
        self.assertTrue(any(h.startswith("improved:") for h in hits), hits)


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
