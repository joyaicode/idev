#!/usr/bin/env python3
"""dev-prove 配方：驱动层全链（start → plan → gate → contracts → prove）。

不跑真 Gobra（那是 install-deps 装好 pdd-kit 后的人工验证）；这里只锁：
1. 配方能被 workflow-check 接受（kind/with/别名都登记过）；
2. drive 打出的 DELEGATE 是 idev-verifier，with.mode 是 prove；
3. contracts 步派 idev-coder（合约落盘走码仓库写租约，不落在 verifier 上）；
4. record 全链走完后 workflow-check 仍干净。

    python3 scripts/test_dev_prove.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lib"))

import testenv  # noqa: E402

testenv.pin()

FEATURE = "prove-demo"
DELEGATION = HERE / "delegation.py"


def write_delegation(repo: Path, record: dict) -> None:
    done = subprocess.run(
        [sys.executable, str(DELEGATION), "write", "--feature", FEATURE],
        cwd=repo, input=json.dumps(record), capture_output=True, text=True,
        env={**os.environ, "IDEV_ENGINE": "python", "IDEV_BIN": "off"},
    )
    assert done.returncode == 0, done.stdout + done.stderr


def cli(repo: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "IDEV_ENGINE": "python", "IDEV_BIN": "off", "PYTHONUNBUFFERED": "1"}
    env.pop("IDEV_PRODUCT_REPO", None)
    return subprocess.run(
        [sys.executable, str(HERE / "workflow.py"), "--repo", str(repo), *args],
        capture_output=True, text=True, env=env, cwd=repo,
    )


def said(done: subprocess.CompletedProcess) -> str:
    return done.stdout + done.stderr


class DevProve(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name).resolve()
        ticket = self.repo / ".idev" / "task" / FEATURE
        (ticket / "verify").mkdir(parents=True)
        (self.repo / ".git").mkdir()
        base = Path(__file__).resolve().parent.parent / "deliver" / "references"
        for src, dst in (
            ("req.example.yaml", "req.yaml"),
            ("arch.example.yaml", "arch.yaml"),
            ("deliver.example.yaml", "deliver.yaml"),
            ("review.example.md", "review.md"),
            ("deliver-eval.example.md", "deliver-eval.md"),
            ("design.example.md", "design.md"),
        ):
            shutil.copy(base / src, ticket / dst)
        (ticket / "baseline.yaml").write_text(
            (base / "baseline.example.yaml").read_text(encoding="utf-8").replace("sealed: false", "sealed: true"),
            encoding="utf-8",
        )
        (ticket / "verify" / "plan.yaml").write_text(
            "schema_version: 1\n"
            f"feature: {FEATURE}\n"
            "mode: prove\n"
            "accepted: false\n"
            "goal: \"When approval.enabled is false, annotated methods run without creating a ticket.\"\n"
            "non_goal: \"Do not change Replay, ticket fields, or OMI channels.\"\n"
            "entry:\n"
            "  kind: diff\n"
            "cases:\n"
            "  - id: fee-correctness-contract\n"
            "    slice_id: skip-when-disabled\n"
            "    baseline_item_id: B1\n"
            "    dimension: correctness\n"
            "    runner: {kind: pdd-kit, command: 'pdd-kit tool gobra check fee.go', selector: 'fee.go::Fee'}\n"
            "    accepted: false\n"
            "    status: UNPROVEN\n"
            "    evidence: not-accepted\n"
            "  - id: enabled-still-intercepts-case\n"
            "    slice_id: keep-enabled\n"
            "    baseline_item_id: B2\n"
            "    dimension: compat\n"
            "    runner: {kind: pdd-kit, command: 'pdd-kit tool gobra check fee.go', selector: 'fee.go::Fee'}\n"
            "    accepted: false\n"
            "    status: UNPROVEN\n"
            "    evidence: not-accepted\n"
            "  - id: replay-untouched-case\n"
            "    slice_id: no-replay-change\n"
            "    baseline_item_id: B3\n"
            "    dimension: compat\n"
            "    runner: {kind: pdd-kit, command: 'pdd-kit tool gobra check fee.go', selector: 'fee.go::Fee'}\n"
            "    accepted: false\n"
            "    status: UNPROVEN\n"
            "    evidence: not-accepted\n"
            "human_signoff:\n"
            "  - id: req\n"
            "    status: PENDING\n",
            encoding="utf-8",
        )

        spec_dir = self.repo / ".idev" / "docs" / "spec"
        spec_dir.mkdir(parents=True)
        (spec_dir / f"{FEATURE}.md").write_text("restates the sealed baseline\n", encoding="utf-8")
        (ticket / "grill.md").write_text(
            "convention: grilling\nfrontier: empty\nshared_understanding: true\n"
            "arch_frontier: empty\narch_shared_understanding: true\n\n"
            "❓ **Q1** - **scope**: settled in the example baseline\n➡️ keep the sealed baseline\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_start_and_delegate_lines(self) -> None:
        done = cli(self.repo, "start", "dev-prove", "--feature", FEATURE)
        self.assertEqual(done.returncode, 0, said(done))
        out = said(cli(self.repo, "workflow.py") if False else cli(self.repo, "next", "--feature", FEATURE))
        self.assertIn("DELEGATE idev-verifier", out)
        self.assertIn("'mode': 'prove'", out)

    def test_contracts_step_goes_to_coder(self) -> None:
        cli(self.repo, "start", "dev-prove", "--feature", FEATURE)
        for step, status in (
            ("plan", "PASS"),
            ("gate-plan", "AUTO"),
        ):
            args = ["record", step, status, "--feature", FEATURE]
            if status == "PASS":
                args += ["--evidence", "verify/plan.yaml"]
            done = cli(self.repo, *args)
            self.assertEqual(done.returncode, 0, f"{step}: {said(done)}")
        # contracts 是 deliver.code_pass（agent idev-coder、verify independent）：
        # coder 落合约、reviewer 独立复核后 record PASS。
        ticket = self.repo / ".idev" / "task" / FEATURE
        brief = {"ticket_home": str(ticket), "repo": str(self.repo), "stage": "code",
                 "must_read": [str(ticket / "arch.yaml")], "idev_root": str(HERE.parent)}
        write_delegation(self.repo, {
            "step": "contracts", "attempt": 1, "kind": "deliver.code_pass",
            "agent": "idev-coder", "brief": brief,
            "report": {"raw": (
                "STATUS: PASS\nEVIDENCE: verify/plan.yaml\n"
                "FACTS: 源码 fee.go:1 and git diff\nDOC_DRIFT: none\nKNOWLEDGE: none\n"
                "ASSUMED: none\nSCOPE: fee.go:Fee\nREAD: fee.go:Fee\nCHANGED: fee.go\n"
                "REVERT: git checkout -- fee.go\nCHANGE_KIND: local\n"
                "CANON_TRIGGER: none\nTABLE_HIT: none\nIDEA_HITS: none\n"
                "REWRITE: 不适用\n"
            )},
        })
        (ticket / "review.md").write_text(
            "STATUS: PASS\nEVIDENCE: review.md\nFACTS: 源码 fee.go:1\nDOC_DRIFT: none\n"
            "KNOWLEDGE: none\nASSUMED: none\n", encoding="utf-8")
        write_delegation(self.repo, {
            "step": "contracts", "attempt": 1, "kind": "deliver.code_pass",
            "agent": "idev-reviewer", "role": "verifier", "brief": brief,
            "report": {"raw": (ticket / "review.md").read_text(encoding="utf-8")},
        })
        done = cli(self.repo, "record", "contracts", "PASS", "--feature", FEATURE,
                   "--evidence", "verify/plan.yaml",
                   "--verified-by", "idev-reviewer", "--verify-evidence", "review.md")
        self.assertEqual(done.returncode, 0, said(done))
        done = cli(self.repo, "record", "prove", "PASS", "--feature", FEATURE,
                   "--evidence", "verify/report.md")
        self.assertEqual(done.returncode, 0, said(done))
        out = said(cli(self.repo, "next", "--feature", FEATURE))
        self.assertIn("gate-result", out)
        check = subprocess.run(
            [sys.executable, str(HERE / "workflow-check.py"), "--run", str(self.repo / ".idev" / "task" / FEATURE / "workflow" / "run.yaml")],
            capture_output=True, text=True,
        )
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)


if __name__ == "__main__":
    unittest.main()
