#!/usr/bin/env python3
"""workflow.py record: the decision branches, driven as a subprocess.

record is the one command that turns agent work into a step status, and
every refusal in it is a rule someone fought for (agent names cannot sign,
findings must be accepted explicitly, verification must be independent).
Those branches had no direct tests — only the shell lanes that drive the
whole conductor — so this suite runs `workflow.py record` as a subprocess
against a minimal ticket and asserts the exit code (0 pass, 2 BLOCKED) and
the one stderr line that names the rule.

The lane is the documented python fallback (IDEV_ENGINE=python,
IDEV_BIN=off): no Go binary or store is needed, and the same yaml
validation runs. The ticket fixture is the shape test_step_land.py and
test/gate-channel.sh already use: a marked product repo, a people.yaml
with one tester, an assisted drive mode, and delegation records written
straight into workflow/delegations/<run_id>/ the way delegation.py does.

    python3 scripts/test_workflow_record.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
KERNEL = HERE.parent
sys.path.insert(0, str(HERE / "lib"))

WORKFLOW = HERE / "workflow.py"

RUN_ID = "01TESTRUN0000000000000000"

# A writer report that fails one machine check (facts-first), everything
# else complete — the minimal delegation that "fails machine checks".
CODER_BAD = (
    "STATUS: PASS\nEVIDENCE: r.md\nSCOPE: src/app.py:main\nREAD: src/app.py:main\n"
    "CHANGED: src/app.py\nREVERT: git checkout -- src/app.py\n"
    "CHANGE_KIND: local\nCANON_TRIGGER: none\nTABLE_HIT: none\nIDEA_HITS: none\n"
    "REWRITE: 不适用\nDOC_DRIFT: none\nKNOWLEDGE: none\nASSUMED: none\n"
)
CODER_GOOD = CODER_BAD.replace(
    "EVIDENCE: r.md\n", "EVIDENCE: r.md\nFACTS: codegraph src/app.py:main\n"
)
REVIEWER = (
    "STATUS: PASS\nEVIDENCE: review.md\nFACTS: read src/app.py:main\n"
    "DOC_DRIFT: none\nKNOWLEDGE: none\nASSUMED: none\n"
)
BRIEF = {"ticket_home": ".idev/task/demo", "repo": ".", "stage": "code",
         "must_read": "conventions/coding.md"}


def _dump(path: Path, data: dict) -> None:
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                    encoding="utf-8")


class RecordCase(unittest.TestCase):
    """One scratch product checkout with a run.yaml the cases mutate."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo = self.base / "one"
        self.ticket = self.repo / ".idev" / "task" / "demo"
        (self.ticket / "workflow").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True,
                       capture_output=True)
        # people.yaml in the checkout is the whitelist the conductor reads;
        # the kernel's own list names real people only (test_signoff.py).
        (self.repo / ".idev" / "people.yaml").write_text("people:\n  - tester\n",
                                                         encoding="utf-8")
        (self.repo / ".idev" / "drive-mode.yaml").write_text("mode: assisted\n",
                                                             encoding="utf-8")
        (self.ticket / "deliver.yaml").write_text("stage: code\nrisk_tier: P1\n",
                                                  encoding="utf-8")
        (self.ticket / "r.md").write_text("ran\n", encoding="utf-8")
        (self.ticket / "review.md").write_text("reviewed\n", encoding="utf-8")
        self.records = self.ticket / "workflow" / "delegations" / RUN_ID
        self.records.mkdir(parents=True)
        self.run_path = self.ticket / "workflow" / "run.yaml"
        self.env = dict(os.environ, IDEV_BIN="off", IDEV_ENGINE="python",
                        IDEV_DATA=str(self.base / "data"))
        self.env.pop("IDEV_ROOT", None)

    # -- fixture helpers ------------------------------------------------

    def start_run(self, steps: list[dict]) -> None:
        _dump(self.run_path, {
            "schema_version": 1, "run_id": RUN_ID, "workflow_id": "demo-flow",
            "feature": "demo", "status": "running", "steps": steps,
        })

    def write_delegation(self, step: str, kind: str, agent: str, raw: str,
                         role: str = "writer", attempt: int = 1) -> None:
        record = {
            "step": step, "kind": kind, "agent": agent, "attempt": attempt,
            "brief": BRIEF, "signals": [],
            "report": {"status": "PASS", "evidence": "review.md", "raw": raw},
        }
        if role == "verifier":
            record["role"] = "verifier"
        name = f"{step}-{attempt}.yaml" if role == "writer" else f"{step}-{attempt}.verify.yaml"
        _dump(self.records / name, record)

    def record(self, step: str, status: str, *extra: str) -> tuple[int, str]:
        done = subprocess.run(
            [sys.executable, str(WORKFLOW), "record", step, status,
             "--run", str(self.run_path), *extra],
            capture_output=True, text=True, env=self.env, cwd=str(self.repo),
            timeout=120,
        )
        return done.returncode, done.stdout + done.stderr

    def step_of(self, step: str) -> dict:
        run = yaml.safe_load(self.run_path.read_text(encoding="utf-8"))
        return next(s for s in run["steps"] if s["id"] == step)

    # -- the branches ---------------------------------------------------

    def test_a_failing_delegation_refuses_plain_pass(self) -> None:
        self.start_run([
            {"id": "c", "kind": "deliver.code_pass"},
            {"id": "g", "kind": "human.gate"},
        ])
        self.write_delegation("c", "deliver.code_pass", "idev-coder", CODER_BAD)
        code, out = self.record("c", "PASS")
        self.assertEqual(code, 2)
        self.assertIn("c's delegation fails machine checks", out)
        self.assertIn("facts-first", out)
        self.assertIn("--accept-with-findings", out)
        self.assertIsNone(self.step_of("c").get("status"))

    def test_accept_with_findings_records_the_acceptance(self) -> None:
        self.start_run([
            {"id": "c", "kind": "deliver.code_pass"},
            {"id": "g", "kind": "human.gate"},
        ])
        self.write_delegation("c", "deliver.code_pass", "idev-coder", CODER_BAD)
        reason = "r.md was attached by hand; the diff is the evidence"
        code, out = self.record("c", "PASS", "--accept-with-findings", reason,
                                "--verified-by", "idev-reviewer",
                                "--verify-evidence", "review.md")
        self.assertEqual(code, 2, out)  # no verifier record yet: chain first
        self.write_delegation("c", "deliver.code_pass", "idev-reviewer",
                              REVIEWER, role="verifier")
        code, out = self.record("c", "PASS", "--accept-with-findings", reason,
                                "--verified-by", "idev-reviewer",
                                "--verify-evidence", "review.md")
        self.assertEqual(code, 0, out)
        accepted = self.step_of("c")["accepted_findings"]
        self.assertEqual(accepted["checks"], ["facts-first"])
        self.assertEqual(accepted["reason"], reason)

    def test_accept_with_findings_without_findings_is_refused(self) -> None:
        self.start_run([
            {"id": "c", "kind": "deliver.code_pass"},
            {"id": "g", "kind": "human.gate"},
        ])
        self.write_delegation("c", "deliver.code_pass", "idev-coder", CODER_GOOD)
        self.write_delegation("c", "deliver.code_pass", "idev-reviewer",
                              REVIEWER, role="verifier")
        code, out = self.record("c", "PASS", "--accept-with-findings", "why",
                                "--verified-by", "idev-reviewer",
                                "--verify-evidence", "review.md")
        self.assertEqual(code, 2)
        self.assertIn("fails no machine check; drop --accept-with-findings", out)
        self.assertIsNone(self.step_of("c").get("status"))

    def test_accept_with_findings_goes_only_with_pass(self) -> None:
        self.start_run([
            {"id": "c", "kind": "deliver.code_pass"},
            {"id": "g", "kind": "human.gate"},
        ])
        self.write_delegation("c", "deliver.code_pass", "idev-coder", CODER_BAD)
        code, out = self.record("c", "FAIL", "--accept-with-findings", "why")
        self.assertEqual(code, 2)
        self.assertIn("--accept-with-findings goes with PASS", out)

    def test_human_gate_refuses_an_agent_name(self) -> None:
        self.start_run([
            {"id": "g", "kind": "human.gate", "with": {"will_write": ["x"]}},
            {"id": "r", "kind": "verify.run"},
        ])
        code, out = self.record("g", "PASS", "--by", "idev-coder",
                                "--quote", "确认")
        self.assertEqual(code, 2)
        self.assertIn("human.gate PASS needs --by with a person's name, not an agent", out)

    def test_human_gate_refuses_a_name_off_the_whitelist(self) -> None:
        self.start_run([
            {"id": "g", "kind": "human.gate", "with": {"will_write": ["x"]}},
            {"id": "r", "kind": "verify.run"},
        ])
        code, out = self.record("g", "PASS", "--by", "ghost",
                                "--quote", "确认")
        self.assertEqual(code, 2)
        self.assertIn("human.gate PASS needs --by with a name listed in people.yaml", out)

    def test_human_gate_passes_with_the_whitelisted_person(self) -> None:
        self.start_run([
            {"id": "g", "kind": "human.gate", "with": {"will_write": ["x"]}},
            {"id": "r", "kind": "verify.run"},
        ])
        code, out = self.record("g", "PASS", "--by", "tester", "--quote", "确认")
        self.assertEqual(code, 0, out)
        signoff = self.step_of("g")["signoff"]
        self.assertEqual(signoff["by"], "tester")
        self.assertEqual(signoff["quote"], "确认")
        self.assertEqual(signoff["assurance"], "chat")

    def test_independent_verification_cannot_be_skipped_or_forged(self) -> None:
        self.start_run([
            {"id": "c", "kind": "deliver.code_pass"},
            {"id": "g", "kind": "human.gate"},
        ])
        self.write_delegation("c", "deliver.code_pass", "idev-coder", CODER_GOOD)
        # 1. no flags at all
        code, out = self.record("c", "PASS")
        self.assertEqual(code, 2)
        self.assertIn("needs independent verification", out)
        self.assertIn("--verified-by idev-reviewer", out)
        # 2. the flags alone are a claim: no verifier record cites the report
        code, out = self.record("c", "PASS", "--verified-by", "idev-reviewer",
                                "--verify-evidence", "review.md")
        self.assertEqual(code, 2)
        self.assertIn("no report from idev-reviewer cites review.md", out)
        # 3. the evidence file itself must exist
        self.write_delegation("c", "deliver.code_pass", "idev-reviewer",
                              REVIEWER, role="verifier")
        (self.ticket / "review.md").unlink()
        code, out = self.record("c", "PASS", "--verified-by", "idev-reviewer",
                                "--verify-evidence", "review.md")
        self.assertEqual(code, 2)
        self.assertIn("verify-evidence not found: review.md", out)

    def test_the_full_independent_chain_records_the_verification(self) -> None:
        self.start_run([
            {"id": "c", "kind": "deliver.code_pass"},
            {"id": "g", "kind": "human.gate"},
        ])
        self.write_delegation("c", "deliver.code_pass", "idev-coder", CODER_GOOD)
        self.write_delegation("c", "deliver.code_pass", "idev-reviewer",
                              REVIEWER, role="verifier")
        code, out = self.record("c", "PASS", "--verified-by", "idev-reviewer",
                                "--verify-evidence", "review.md")
        self.assertEqual(code, 0, out)
        step = self.step_of("c")
        self.assertEqual(step["status"], "PASS")
        self.assertEqual(step["verification"]["by"], "idev-reviewer")
        self.assertEqual(step["verification"]["evidence"], "review.md")

    def test_auto_is_refused_without_declared_tiers(self) -> None:
        self.start_run([
            {"id": "g", "kind": "human.gate", "with": {"will_write": ["x"]}},
            {"id": "r", "kind": "verify.run"},
        ])
        code, out = self.record("g", "AUTO")
        self.assertEqual(code, 2)
        self.assertIn("may not pass on machine checks at P1", out)
        self.assertIn("it needs a person's signoff", out)

    def test_a_gate_is_skipped_only_with_evidence(self) -> None:
        self.start_run([
            {"id": "g", "kind": "human.gate", "with": {"will_write": ["x"]}},
            {"id": "r", "kind": "verify.run"},
        ])
        code, out = self.record("g", "SKIPPED")
        self.assertEqual(code, 2)
        self.assertIn("a gate is skipped only with --evidence", out)
        code, out = self.record("g", "SKIPPED", "--evidence", "signed at req time")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.step_of("g")["status"], "SKIPPED")

    def test_a_settled_step_needs_a_note_to_change(self) -> None:
        self.start_run([
            {"id": "g", "kind": "human.gate", "with": {"will_write": ["x"]}},
            {"id": "r", "kind": "verify.run"},
        ])
        code, out = self.record("g", "PASS", "--by", "tester", "--quote", "确认")
        self.assertEqual(code, 0, out)
        code, out = self.record("g", "PASS", "--by", "tester", "--quote", "确认")
        self.assertEqual(code, 2)
        self.assertIn("g is already PASS; changing it needs --note", out)
        code, out = self.record("g", "PASS", "--by", "tester", "--quote", "确认",
                                "--note", "recorded again on purpose")
        self.assertEqual(code, 0, out)
        run = yaml.safe_load(self.run_path.read_text(encoding="utf-8"))
        self.assertTrue(any("PASS -> PASS" in r["note"] for r in run["revisions"]))


if __name__ == "__main__":
    unittest.main()
