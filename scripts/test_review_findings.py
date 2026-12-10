#!/usr/bin/env python3
"""The finding ledger: four states, anchors, dismissal reasons, recurrence.

Bugbot tracks each finding's resolution. idev's review.md carried two
states and no checks; these tests lock the four-state machine the push
gate and ticket-metrics now consume — especially the two shapes that were
silent before: a dismissal without a reason, and a "resolved" finding that
came back.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "review-findings.py"


def _load():
    spec = importlib.util.spec_from_file_location("rf", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FindingLedger(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve() / "one"
        (self.repo / ".idev" / "task" / "demo").mkdir(parents=True)
        self.rf = _load()

    def write_review(self, text: str) -> Path:
        path = self.repo / ".idev" / "task" / "demo" / "review.md"
        path.write_text(text, encoding="utf-8")
        return path

    def run_cmd(self, *extra: str) -> tuple[int, str]:
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), *extra],
            capture_output=True, text=True, timeout=60,
        )
        return done.returncode, done.stdout + done.stderr

    # --- the report says which code it judged ---------------------------

    def test_a_report_naming_candidate_and_baseline_warns_nothing(self) -> None:
        path = self.write_review(
            "feature: demo\ncandidate: 工作区 +12 -3，未跟踪 1\ncode_baseline: origin/master\n"
            "by: idev-reviewer\n\n## 正式发现\n\n### I1 待签收\nsrc/a.py:run 有问题\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("review-needs-candidate", out)

    def test_a_report_without_them_warns_but_passes(self) -> None:
        # The findings may still be right, so nothing is refused; the person
        # is told the report cannot be told from a stale one.
        path = self.write_review(
            "feature: demo\nby: idev-reviewer\n\n## 正式发现\n\n### I1 待签收\nsrc/a.py:run 有问题\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertEqual(rc, 0, out)
        self.assertIn("review-needs-candidate", out)

    def test_a_template_placeholder_is_not_a_value(self) -> None:
        path = self.write_review(
            "candidate: <受审的是哪个代码状态>\ncode_baseline: origin/master\n"
            "by: idev-reviewer\n\n### I1 待签收\nsrc/a.py:run 有问题\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertIn("review-needs-candidate", out)

    def test_a_field_quoted_in_a_finding_is_not_the_header(self) -> None:
        path = self.write_review(
            "by: idev-reviewer\n\n### I1 待签收\ncandidate: src/a.py 里的写法\nsrc/a.py:run 有问题\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertIn("review-needs-candidate", out)

    # --- the five axes: a bare verdict is not a check ----------------------

    def test_each_axis_needs_something_beside_its_verdict(self) -> None:
        self.write_review(
            "feature: demo\n\n### I1 待签收\nsrc/a.py:run 有问题\n\n"
            "- 五轴: 正确性过（6 个场景有单测）；可读性过；架构过（未引入新抽象）；安全过；性能不评（T9）\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertEqual(rc, 0, out)
        self.assertIn("axis-without-reason — 可读性、安全", out)

    def test_axes_with_a_reason_are_not_reported(self) -> None:
        self.write_review(
            "### I1 待签收\nsrc/a.py:run 有问题\n\n"
            "- 正确性：6 个场景均有对应单测\n- 可读性：变更方向清晰\n- 架构：未引入新抽象\n"
            "- 安全：无新增敏感信息\n- 性能：无新增循环\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("axis-without-reason", out)

    def test_an_axis_on_its_own_line_with_nothing_after_the_colon(self) -> None:
        self.write_review(
            "### I1 待签收\nsrc/a.py:run 有问题\n\n- 正确性：有单测\n- 可读性：\n- 性能：\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertIn("axis-without-reason — 可读性、性能", out)

    def test_the_report_is_found_on_the_ticket_too(self) -> None:
        # The reviewer is told to write under the work directory. A report
        # that is only on the deliverable ticket is still a report: three
        # kafka-project tickets had one there and were answered "no review.md".
        ticket = self.repo / "docs" / "task" / "demo"
        ticket.mkdir(parents=True)
        # A real ticket carries deliver.yaml; without it the layout is the
        # native one and the work directory is the ticket itself.
        (ticket / "deliver.yaml").write_text("feature: demo\nstage: code\n", encoding="utf-8")
        (ticket / "review.md").write_text("### I1 待签收\nsrc/a.py:run 有问题\n", encoding="utf-8")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertEqual(rc, 0, out)
        self.assertIn("review-findings PASS 1 findings", out)

    # --- a lens round is due and the report has no trace of it ------------

    def test_a_ticket_that_is_due_a_lens_round_is_reported_when_none_is_recorded(self) -> None:
        home = self.repo / ".idev" / "task" / "demo"
        (home / "baseline.yaml").write_text(
            "goal: x\nassumptions:\n  - 本地环境的耗时与用户实际感受一致\nitems: []\n", encoding="utf-8")
        self.write_review("### I1 待签收\nsrc/a.py:run 有问题\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertEqual(rc, 0, out)
        self.assertIn("lens-not-recorded", out)

    def test_a_recorded_lens_round_is_not_reported(self) -> None:
        home = self.repo / ".idev" / "task" / "demo"
        (home / "baseline.yaml").write_text("goal: x\nassumptions:\n  - a\nitems: []\n", encoding="utf-8")
        self.write_review("### I1 待签收\nsrc/a.py:run 有问题\n\n- 多角色镜头（dev / test / ops）: 零 finding\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertNotIn("lens-not-recorded", out)

    def test_every_report_on_a_ticket_with_a_baseline_owes_the_lens_round(self) -> None:
        # 2026-12-10: the round no longer depends on the risk tier or on the
        # ticket admitting its own premise risk. A plain P1 ticket with no
        # assumptions is still reviewed by every role.
        home = self.repo / ".idev" / "task" / "demo"
        (home / "baseline.yaml").write_text("goal: x\nitems: []\n", encoding="utf-8")
        self.write_review("### I1 待签收\nsrc/a.py:run 有问题\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertIn("lens-not-recorded", out)

    def test_a_report_with_no_baseline_is_not_asked_for_a_lens_round(self) -> None:
        # The whole-repo recipe and a ticketless review have no baseline to
        # challenge against; nothing is owed there.
        home = self.repo / ".idev" / "task" / "demo"
        home.mkdir(parents=True, exist_ok=True)
        self.write_review("### I1 待签收\nsrc/a.py:run 有问题\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertNotIn("lens-not-recorded", out)

    # --- fix rounds, for the cross-step stop ------------------------------

    def test_stats_counts_fix_rounds_of_open_findings_only(self) -> None:
        path = self.write_review(
            "### I1 待签收\nsrc/a.py:run 有问题\n- fix 轮次: 2\n"
            "### I2 已签收\nsrc/b.py:go 有问题\n- fix 轮次: 1\n"
            "### I3 已解决\nsrc/c.py:go 已修\n- fix 轮次: 2\n"
            "### I4 待签收\nsrc/d.py:go 有问题\n")
        rc, out = self.run_cmd("stats", "--feature", "demo")
        self.assertEqual(rc, 0, out)
        self.assertIn("fix-rounds: I2 1", out)
        self.assertIn("fix-rounds: I1 2 (达到 2 轮仍未关闭，交人决定)", out)
        self.assertNotIn("fix-rounds: I3", out)
        self.assertNotIn("fix-rounds: I4", out)

    # --- the four states parse ------------------------------------------

    def test_all_four_states_parse(self) -> None:
        items = self.rf.parse(
            "### I1 待签收\na\n### I2 已签收\nb\n### I3 已解决\nc\n### I4 已驳回\nd\n")
        self.assertEqual([i["status"] for i in items],
                         ["待签收", "已签收", "已解决", "已驳回"])

    # --- check: anchor and reason ---------------------------------------

    def test_a_finding_without_an_anchor_fails(self) -> None:
        self.write_review("### I1 待签收\n某处有个问题,说不清在哪\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertEqual(rc, 1)
        self.assertIn("finding-needs-anchor", out)

    def test_a_dismissal_without_a_reason_fails(self) -> None:
        self.write_review(
            "### I1 已驳回\nFoo.java:parse — 重复报,不修\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertEqual(rc, 1)
        self.assertIn("dismissed-needs-why", out)

    def test_a_dismissal_with_a_reason_passes(self) -> None:
        self.write_review(
            "### I1 已驳回\nFoo.java:parse — 重复报\n驳回: C14 例外,coding.md 明文允许\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertEqual(rc, 0)

    def test_clean_report_passes(self) -> None:
        self.write_review(
            "### I1 待签收\nFoo.java:parse — 空串返回空列表\n"
            "### I2 已解决\nBar.java:handle — 修复: 补 guard\n结果: verify 绿\n")
        rc, out = self.run_cmd("check", "--feature", "demo")
        self.assertEqual(rc, 0)

    def test_no_review_md_passes(self) -> None:
        rc, out = self.run_cmd("check", "--feature", "never-reviewed")
        self.assertEqual(rc, 0)
        self.assertIn("PASS", out)

    # --- recurrence ------------------------------------------------------

    def test_a_resolved_anchor_come_back_warns(self) -> None:
        review = self.write_review(
            "### I1 待签收\nFoo.java:parse — 又回来了\n\n## 既往轮次\n"
            "### I9 已解决\nFoo.java:parse — 上次修过\n")
        items = self.rf.parse(review.read_text(encoding="utf-8"))
        # resolved_before reads the 既往轮次 section
        rc = self.rf.check(items, self.rf._resolved_before(
            review, review.read_text(encoding="utf-8")))
        # check() only FAILs on errors; the recurrence is a WARN on stderr.
        # Assert the warning fired through the command instead.
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo),
             "check", "--feature", "demo"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0)
        self.assertIn("finding-recurred", done.stderr)

    # --- stats -----------------------------------------------------------

    def test_stats_counts_all_four_states(self) -> None:
        self.write_review(
            "### I1 待签收\nFoo.java:parse — a\n### I2 已签收\nFoo.java:x — b\n"
            "### I3 已解决\nBar.java:y — c\n### I4 已驳回\nBaz.java:z — d\n"
            "驳回: 误报\n")
        rc, out = self.run_cmd("stats", "--feature", "demo")
        self.assertEqual(rc, 0)
        self.assertIn("findings: 4", out)
        self.assertIn("签收 1", out)
        self.assertIn("解决 1", out)
        self.assertIn("驳回 1", out)
        self.assertIn("open 2", out)


if __name__ == "__main__":
    unittest.main()
