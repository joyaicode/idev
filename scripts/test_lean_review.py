#!/usr/bin/env python3
"""lean-review.assess: lenses match the ticket, the stage, and the merge.

The lens roster is the whole mechanism, and it has two axes now: what the
ticket can hit (UI items, config paths) and which stage is asking — a code
round owes no product lens, a test round owes no dev lens, and every stage
routes findings to a different carrier (grill / review.md / the dimension
table / the hypothesis ledger). A finding routed to the wrong carrier
either wakes the person for something review.fix would have fixed, or
quietly dies in a file nobody reads.

Every stage gate runs the round since 2026-12-10, so the roster no longer
depends on the risk tier; what a ticket can hit still narrows it. Each lens
also states the retrieval floor it owes before concluding (KNOWLEDGE_MIN),
which the executor's KNOWLEDGE: line is read against.

    python3 scripts/test_lean_review.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "lean-review.py"


def load_lean():
    spec = importlib.util.spec_from_file_location("lean_review", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LensAssess(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = load_lean()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="idev-lean-")
        self.repo = Path(self._tmp.name)
        self.home = self.repo / "docs" / "task" / "lr"
        self.home.mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _baseline(self, body: str) -> None:
        (self.home / "baseline.yaml").write_text(body, encoding="utf-8")

    def _deliver(self, tier: str = "P1") -> None:
        (self.home / "deliver.yaml").write_text("risk_tier: %s\n" % tier, encoding="utf-8")

    def _lenses(self, result: dict) -> set[str]:
        return {s["id"] for s in result["shards"]}

    def test_p1_runs_at_every_gate(self) -> None:
        # 2026-12-10: the round is not an amplifier for risky tickets any
        # more. A plain P1 ticket still gets the lenses its content can hit.
        self._baseline('feature: lr\ngoal: "g"\nnon_goal: "n"\nitems:\n  - id: B1\n    must: "m"\n')
        self._deliver("P1")
        for stage in self.mod.STAGES:
            result = self.mod.assess(self.repo, "lr", stage)
            self.assertEqual(result["decision"], "LENS", stage)
            self.assertTrue(result["shards"], "stage %s owed no lens" % stage)

    def test_arch_gate_always_owes_the_architect(self) -> None:
        # The person's ask: role architects take part in every review. The
        # arch gate is the one that reads a design, so the architect lens is
        # owed there whatever the tier or the content.
        self._baseline('feature: lr\ngoal: "g"\nnon_goal: "n"\nitems:\n  - id: B1\n    must: "m"\n')
        self._deliver("P1")
        for stage in self.mod.STAGES:
            result = self.mod.assess(self.repo, "lr", stage)
            if stage == "arch":
                self.assertIn("architect", self._lenses(result))
            elif stage == "req-review":
                # A requirement names no design yet; the architect challenges
                # the plan, not the words of the requirement.
                self.assertNotIn("architect", self._lenses(result))

    def test_p0_and_p1_owe_the_same_req_review_roster(self) -> None:
        self._baseline('feature: lr\ngoal: "g"\nnon_goal: "n"\nitems:\n  - id: B1\n    must: "m"\n')
        self._deliver("P0")
        p0 = self._lenses(self.mod.assess(self.repo, "lr", "req-review"))
        self._deliver("P1")
        p1 = self._lenses(self.mod.assess(self.repo, "lr", "req-review"))
        self.assertEqual(p0, p1, "the risk tier no longer decides who reviews")
        self.assertIn("product", p1)
        self.assertNotIn("architect", p1, "plain req-review owes no architect lens")

    def test_ui_item_adds_ui_lens_only_where_it_exists(self) -> None:
        self._baseline(
            'feature: lr\ngoal: "g"\nnon_goal: "n"\nassumptions:\n'
            '  - {what: w, basis: b, check: c, if_false: f}\n'
            'items:\n  - id: B1\n    must: "m"\n    ui:\n      screen: s\n'
        )
        self._deliver()
        result = self.mod.assess(self.repo, "lr", "req-review")
        self.assertIn("ui", self._lenses(result))
        self.assertNotIn("ops", self._lenses(result), "req-review without config touch owes no ops lens")

    def test_req_review_owes_no_ops_lens_even_with_config(self) -> None:
        # Five-stage law: ops challenges the arch plan (A6, rollback), not
        # the requirement. A config path in req-review narrows nothing.
        self._baseline(
            'feature: lr\ngoal: "g"\nnon_goal: "n"\nassumptions:\n'
            '  - {what: w, basis: b, check: c, if_false: f}\nitems:\n  - id: B1\n    must: "m"\n'
        )
        self._deliver()
        (self.home / "arch.yaml").write_text(
            'approach: "a"\ninclude:\n  - "src/main/resources/application-config.yml"\n',
            encoding="utf-8",
        )
        result = self.mod.assess(self.repo, "lr", "req-review")
        self.assertNotIn("ops", self._lenses(result))
        result = self.mod.assess(self.repo, "lr", "arch")
        self.assertIn("ops", self._lenses(result))

    def test_arch_stage_widens_the_roster(self) -> None:
        self._baseline('feature: lr\ngoal: "g"\nnon_goal: "n"\nitems:\n  - id: B1\n    must: "m"\n')
        self._deliver("P0")
        (self.home / "arch.yaml").write_text(
            'approach: "a"\ninclude:\n  - "src/x.py"\nimpact_candidates: ["x"]\n',
            encoding="utf-8",
        )
        result = self.mod.assess(self.repo, "lr", "arch")
        lenses = self._lenses(result)
        self.assertEqual(lenses, {"product", "architect", "dev", "test", "ops"},
                         "arch stage without a ui block drops the ui lens: %s" % lenses)
        for shard in result["shards"]:
            self.assertEqual(shard["merge"], "grill",
                             "arch findings go to the person via grill: %s" % shard["id"])

    def test_every_lens_names_its_rulers(self) -> None:
        self._baseline('feature: lr\ngoal: "g"\nnon_goal: "n"\nitems:\n  - id: B1\n    must: "m"\n')
        self._deliver("P0")
        result = self.mod.assess(self.repo, "lr", "arch")
        for shard in result["shards"]:
            self.assertTrue(shard["rulers"], "lens %s carries no ruler" % shard["id"])
            self.assertIn("失败场景", shard["scope"], "lens %s brief lost the anti-padding rules" % shard["id"])

    # ---- stage matrix: each stage owes its own lenses and carrier ------

    def _risky(self) -> None:
        self._baseline(
            'feature: lr\ngoal: "g"\nnon_goal: "n"\nassumptions:\n'
            '  - {what: w, basis: b, check: c, if_false: f}\nitems:\n  - id: B1\n    must: "m"\n'
        )
        self._deliver("P0")

    def test_code_round_owes_no_product_or_architect_lens(self) -> None:
        self._risky()
        result = self.mod.assess(self.repo, "lr", "code")
        lenses = self._lenses(result)
        self.assertEqual(lenses, {"dev", "test", "ops"},
                         "code re-audits the implementation, not the sealed plan: %s" % lenses)
        for shard in result["shards"]:
            self.assertEqual(shard["merge"], "review-md",
                             "code findings ride review.fix, not the person: %s" % shard["id"])

    def test_test_round_merges_into_the_dimension_table(self) -> None:
        self._risky()
        result = self.mod.assess(self.repo, "lr", "test")
        for shard in result["shards"]:
            self.assertEqual(shard["merge"], "dimension-table",
                             "test findings fix UNPROVEN or add cases: %s" % shard["id"])

    def test_ops_round_owens_two_lenses_and_the_ledger(self) -> None:
        self._risky()
        result = self.mod.assess(self.repo, "lr", "ops")
        lenses = self._lenses(result)
        self.assertEqual(lenses, {"dev", "ops"},
                         "ops round is the closed loop's own step: %s" % lenses)
        for shard in result["shards"]:
            self.assertEqual(shard["merge"], "hypothesis",
                             "ops findings become falsifiable hypotheses: %s" % shard["id"])

    def test_ops_product_lens_needs_a_user_visible_phenomenon(self) -> None:
        self._risky()
        (self.home / "ops.yaml").write_text("phenomenon: 用户在页面上看不到审批按钮\n", encoding="utf-8")
        result = self.mod.assess(self.repo, "lr", "ops")
        self.assertIn("product", self._lenses(result))
        # and the negative: an infra-only phenomenon drops it
        (self.home / "ops.yaml").write_text("phenomenon: 消费组 lag 堆积\n", encoding="utf-8")
        result = self.mod.assess(self.repo, "lr", "ops")
        self.assertNotIn("product", self._lenses(result))

    def test_every_lens_states_the_retrieval_floor(self) -> None:
        # The person's ask: more retrieval rounds before a conclusion. The
        # floor is stated in the brief the lens reads, so a lens cannot
        # finish without knowing how many rounds it owes.
        self._risky()
        for stage in self.mod.STAGES:
            for shard in self.mod.assess(self.repo, "lr", stage)["shards"]:
                self.assertEqual(shard["knowledge_min"], self.mod.KNOWLEDGE_MIN, shard["id"])
                self.assertIn("knowledge.py search", shard["scope"], shard["id"])
                self.assertIn("%d 轮" % self.mod.KNOWLEDGE_MIN, shard["scope"], shard["id"])
                self.assertIn("KNOWLEDGE:", shard["scope"], "the lens was not told where to report it")
                self.assertIn("第一手证据", shard["scope"], "the evidence rule left the brief")
        self.assertGreaterEqual(self.mod.KNOWLEDGE_MIN, 3)

    def test_render_carries_the_retrieval_floor_and_evidence_rule(self) -> None:
        self._risky()
        text = self.mod.render(self.mod.assess(self.repo, "lr", "arch"), "lr")
        self.assertIn("knowledge.py search 至少检索 %d 轮" % self.mod.KNOWLEDGE_MIN, text)
        self.assertIn("KNOWLEDGE:", text)
        self.assertIn("第一手证据", text)

    def test_render_names_the_wave_merge_per_stage(self) -> None:
        self._risky()
        for stage, expect in (
            ("code", "idev-reviewer"),
            ("test", "idev-verifier"),
            ("ops", "idev-ops"),
            ("req-review", "独立子代理"),
            ("arch", "独立子代理"),
        ):
            result = self.mod.assess(self.repo, "lr", stage)
            text = self.mod.render(result, "lr")
            self.assertIn(expect, text, "stage %s lost its dispatch note" % stage)

    # ---- brief / land: one whole brief per lens, one recorded reply ------

    def test_brief_carries_the_floor_the_evidence_rule_and_the_report_line(self) -> None:
        # 2026-12-11: the first real arch round after the always-on change
        # hand-wrote its briefs and lost all three. The brief is printed by
        # the tool now, so they cannot be retyped away.
        (self.home / "arch.yaml").write_text('approach: "a"\ninclude:\n  - "src/x.py"\n', encoding="utf-8")
        result = self.mod.assess(self.repo, "lr", "arch")
        text = self.mod.brief_text(result, "architect", "lr", self.repo)
        self.assertIn("架构师", text)
        self.assertIn("至少检索 %d 轮" % self.mod.KNOWLEDGE_MIN, text)
        self.assertIn("knowledge.py search", text)
        self.assertIn("knowledge.py read", text)
        self.assertIn("KNOWLEDGE:", text)
        self.assertIn("没有第一手证据不下结论", text)
        self.assertIn("零 finding 合法", text)
        self.assertIn("来源：lean-review architect", text)
        # The ruler is opened to the page the lens can read.
        self.assertIn(str(self.mod.Path(self.mod.__file__).resolve().parents[1] / "conventions" / "canon.md"), text)
        self.assertIn("票目录：%s" % self.mod.doc_home.homes(self.repo, "lr")["task"], text)

    def test_brief_for_a_lens_not_in_the_round_is_refused_and_names_the_round(self):
        (self.home / "arch.yaml").write_text('approach: "a"\ninclude:\n  - "src/x.py"\n', encoding="utf-8")
        result = self.mod.assess(self.repo, "lr", "arch")
        with self.assertRaises(SystemExit) as caught:
            self.mod.brief_text(result, "ui", "lr", self.repo)
        self.assertIn("product, architect, dev, test, ops", str(caught.exception))

    def test_land_records_the_reply_and_says_what_is_still_waiting(self):
        import contextlib, io
        (self.home / "arch.yaml").write_text('approach: "a"\ninclude:\n  - "src/x.py"\n', encoding="utf-8")
        reply = "LENS: architect  FINDINGS: 2\n\nKNOWLEDGE: 4 轮\nUNPROVEN: 无\nREAD: a.md\n"
        buf = io.StringIO()
        real_stdin, self.mod.sys.stdin = self.mod.sys.stdin, io.StringIO(reply)
        try:
            with contextlib.redirect_stdout(buf):
                rc = self.mod.main(["land", "--feature", "lr", "--repo", str(self.repo),
                                    "--stage", "arch", "--lens", "architect"])
        finally:
            self.mod.sys.stdin = real_stdin
        out = buf.getvalue()
        self.assertEqual(rc, 0, out)
        self.assertIn("ROUND OPEN", out)
        self.assertIn("reported=architect", out)
        self.assertIn("waiting=product,dev,test,ops", out)
        # Replies land under the work directory (review intermediates live
        # there), not on the deliverable ticket.
        landed = self.mod.doc_home.homes(self.repo, "lr")["work"] / "review" / "lens" / "arch" / "architect.md"
        self.assertTrue(landed.is_file())
        body = landed.read_text(encoding="utf-8")
        self.assertIn("lens: architect", body)
        self.assertIn("findings: 2", body)
        self.assertIn("knowledge_min: %d" % self.mod.KNOWLEDGE_MIN, body)
        self.assertIn("KNOWLEDGE: 4 轮", body)
        # The other four report; the round closes.
        for lens in ("product", "dev", "test", "ops"):
            buf = io.StringIO()
            real_stdin, self.mod.sys.stdin = self.mod.sys.stdin, io.StringIO("LENS: %s  FINDINGS: 0\n" % lens)
            try:
                with contextlib.redirect_stdout(buf):
                    self.mod.main(["land", "--feature", "lr", "--repo", str(self.repo),
                                   "--stage", "arch", "--lens", lens])
            finally:
                self.mod.sys.stdin = real_stdin
        self.assertIn("ROUND COMPLETE", buf.getvalue())


    def test_land_twice_keeps_one_front_matter(self):
        # 2026-12-11: re-landing a file land itself wrote stacked a second
        # front matter on top of the first one and lost the findings count.
        import contextlib, io
        (self.home / "arch.yaml").write_text('approach: "a"\ninclude:\n  - "src/x.py"\n', encoding="utf-8")
        reply = "LENS: architect  FINDINGS: 2\n\nKNOWLEDGE: 4 轮\nUNPROVEN: 无\nREAD: a.md\n"
        for _ in range(2):
            buf = io.StringIO()
            real_stdin, self.mod.sys.stdin = self.mod.sys.stdin, io.StringIO(reply)
            try:
                with contextlib.redirect_stdout(buf):
                    self.mod.main(["land", "--feature", "lr", "--repo", str(self.repo),
                                   "--stage", "arch", "--lens", "architect"])
            finally:
                self.mod.sys.stdin = real_stdin
        landed = self.mod.doc_home.homes(self.repo, "lr")["work"] / "review" / "lens" / "arch" / "architect.md"
        body = landed.read_text(encoding="utf-8")
        self.assertEqual(body.count("---"), 2, body)
        self.assertIn("findings: 2", body)
        self.assertIn("KNOWLEDGE: 4 轮", body)

    def test_land_of_an_already_recorded_file_keeps_its_own_front_matter(self):
        # The file handed to --file is the reply itself when it was landed
        # before: its front matter is read back, not stacked.
        import contextlib, io
        (self.home / "arch.yaml").write_text('approach: "a"\ninclude:\n  - "src/x.py"\n', encoding="utf-8")
        buf = io.StringIO()
        real_stdin, self.mod.sys.stdin = self.mod.sys.stdin, io.StringIO(
            "LENS: architect  FINDINGS: 3\nKNOWLEDGE: 无\nUNPROVEN: 无\nREAD: -\n")
        try:
            with contextlib.redirect_stdout(buf):
                self.mod.main(["land", "--feature", "lr", "--repo", str(self.repo),
                               "--stage", "arch", "--lens", "architect"])
        finally:
            self.mod.sys.stdin = real_stdin
        landed = self.mod.doc_home.homes(self.repo, "lr")["work"] / "review" / "lens" / "arch" / "architect.md"
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                self.mod.main(["land", "--feature", "lr", "--repo", str(self.repo),
                               "--stage", "arch", "--lens", "architect", "--file", str(landed)])
        except Exception:
            pass
        body = landed.read_text(encoding="utf-8")
        self.assertEqual(body.count("---"), 2, body)
        self.assertIn("findings: 3", body)

    def test_land_names_what_the_reply_left_out(self):
        import contextlib, io
        (self.home / "arch.yaml").write_text('approach: "a"\ninclude:\n  - "src/x.py"\n', encoding="utf-8")
        buf = io.StringIO()
        real_stdin, self.mod.sys.stdin = self.mod.sys.stdin, io.StringIO("LENS: architect  FINDINGS: 1\n一条 finding\n")
        try:
            with contextlib.redirect_stdout(buf):
                self.mod.main(["land", "--feature", "lr", "--repo", str(self.repo), "--stage", "arch", "--lens", "architect"])
        finally:
            self.mod.sys.stdin = real_stdin
        self.assertIn("WARN 回报缺 KNOWLEDGE:、UNPROVEN:、READ:", buf.getvalue())

    # ---- the signoff gate: every lens has reported ------------------------

    def _arch_ticket(self) -> None:
        self._baseline('feature: lr\ngoal: "g"\nnon_goal: "n"\nitems:\n  - id: B1\n    must: "m"\n')
        self._deliver("P1")
        (self.home / "arch.yaml").write_text('approach: "a"\ninclude:\n  - "src/x.py"\n', encoding="utf-8")

    def test_round_is_open_until_every_lens_has_reported(self) -> None:
        self._arch_ticket()
        self.assertEqual(self.mod.round_open(self.repo, "lr", "arch"),
                         ["product", "architect", "dev", "test", "ops"])
        folder = self.mod._round_dir(self.repo, "lr", "arch")
        folder.mkdir(parents=True)
        (folder / "architect.md").write_text("LENS: architect  FINDINGS: 0\n", encoding="utf-8")
        self.assertEqual(self.mod.round_open(self.repo, "lr", "arch"),
                         ["product", "dev", "test", "ops"], "one lens back is not the round")
        for lens in ("product", "dev", "test", "ops"):
            (folder / ("%s.md" % lens)).write_text("LENS: %s  FINDINGS: 0\n" % lens, encoding="utf-8")
        self.assertEqual(self.mod.round_open(self.repo, "lr", "arch"), [])

    def test_a_ticket_with_no_baseline_owes_no_round(self) -> None:
        # The whole-repo recipe and a ticketless review have no baseline to
        # challenge against.
        self._deliver("P1")
        (self.home / "arch.yaml").write_text('approach: "a"\n', encoding="utf-8")
        self.assertEqual(self.mod.round_open(self.repo, "lr", "arch"), [])

    def test_brief_refuses_a_stage_whose_lenses_merge_into_an_existing_wave(self):
        # code / test / ops lenses ride an existing delegation brief; there is
        # no separate lens brief to print there.
        self._risky()
        result = self.mod.assess(self.repo, "lr", "code")
        with self.assertRaises(SystemExit):
            self.mod.brief_text(result, "dev", "lr", self.repo, independent_only=True)


if __name__ == "__main__":
    unittest.main()

