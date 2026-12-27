"""tool-calls scene scheduler: which optional tool this step should reach for.

Covers the contract of scripts/lib/tool_calls.py and the brief wiring:
table shape, kind/goal_any/repo_has matching, probe absence, fail-open on a
broken table, and the 可用工具 row in a printed brief (replay prints the
stored rows verbatim).
"""
from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS / "lib"))

import tool_calls  # noqa: E402


def _write_table(root: Path, body: str) -> None:
    refs = root / "references"
    refs.mkdir(parents=True, exist_ok=True)
    (refs / "tool-calls.yaml").write_text(body, encoding="utf-8")


BASE_TABLE = """\
schema_version: 1
calls:
  - id: alpha
    when: {kinds: [review.report]}
    probe: surely-missing-binary-xyz
    hint: alpha hint
    boundary: 外部工具 §A
  - id: beta
    when: {kinds: [review.report], goal_any: [性能, 耗时]}
    hint: beta hint
    boundary: 外部工具 §B
  - id: gamma
    when: {kinds: [deliver.code_pass], repo_has: [pom.xml]}
    hint: gamma hint
  - id: delta
    when: {kinds: [route.s4]}
    probe: python3
    hint: delta hint
"""


class TableTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._saved_table = tool_calls.TABLE
        tool_calls.TABLE = self.root / "references" / "tool-calls.yaml"
        _write_table(self.root, BASE_TABLE)

    def tearDown(self) -> None:
        tool_calls.TABLE = self._saved_table
        self._tmp.cleanup()

    def test_kind_match_without_probe(self) -> None:
        # alpha matches review.report but its probe binary is absent: no row.
        rows = tool_calls.lines("review.report", repo=self.root)
        self.assertEqual(rows, [])

    def test_probe_present_yields_row(self) -> None:
        # delta's probe (python3) exists on PATH in any sane environment.
        rows = tool_calls.lines("route.s4", repo=self.root)
        self.assertEqual(len(rows), 1)
        self.assertIn("delta", rows[0])
        self.assertIn("delta hint", rows[0])

    def test_goal_any_requires_goal_word(self) -> None:
        # beta needs a goal word; a ticket without one yields nothing.
        ticket = self.root / "ticket"
        ticket.mkdir()
        (ticket / "deliver.yaml").write_text("goal: 修复登录报错\n", encoding="utf-8")
        self.assertEqual(tool_calls.lines("review.report", repo=self.root, ticket=ticket, feature="f"), [])
        (ticket / "deliver.yaml").write_text(
            "goal: 登录接口耗时优化\ncase_intents: []\n", encoding="utf-8")
        rows = tool_calls.lines("review.report", repo=self.root, ticket=ticket, feature="f")
        self.assertEqual(len(rows), 1)
        self.assertIn("beta", rows[0])

    def test_repo_has_gate(self) -> None:
        # gamma needs pom.xml at the repo root; without it, no row.
        repo = self.root / "repo"
        repo.mkdir()
        self.assertEqual(tool_calls.lines("deliver.code_pass", repo=repo), [])
        (repo / "pom.xml").write_text("<project/>", encoding="utf-8")
        rows = tool_calls.lines("deliver.code_pass", repo=repo)
        self.assertEqual(len(rows), 1)
        self.assertIn("gamma hint", rows[0])

    def test_no_kind_no_stage_is_empty(self) -> None:
        self.assertEqual(tool_calls.lines("", repo=self.root), [])

    def test_broken_table_fail_open(self) -> None:
        # safeyalm quietly returns None on malformed yaml; a calls entry that
        # is not a mapping also fails open — either way, no rows, no crash.
        (self.root / "references" / "tool-calls.yaml").write_text(
            "calls: [ {bad yaml", encoding="utf-8")
        rows = tool_calls.lines("review.report", repo=self.root)
        self.assertEqual(rows, [])
        # A row with neither when nor hint is inert: no kind can match it
        # unless kinds is empty — guard the loader against that too.
        _write_table(self.root, BASE_TABLE + """\
  - id: empty-when
    when: {}
""")
        rows = tool_calls.lines("review.report", repo=self.root)
        self.assertEqual(rows, [])

    def test_non_list_calls_fail_open(self) -> None:
        _write_table(self.root, "schema_version: 1\ncalls: 42\n")
        self.assertEqual(tool_calls.lines("review.report", repo=self.root), [])

    def test_row_shape_carries_boundary(self) -> None:
        # delta has no boundary field: the row is bare. Add one that has it.
        _write_table(self.root, BASE_TABLE + """\
  - id: eps
    when: {kinds: [ops.classify]}
    probe: python3
    hint: eps hint
    boundary: 外部工具 §E
""")
        rows = tool_calls.lines("ops.classify", repo=self.root)
        self.assertEqual(len(rows), 1)
        self.assertIn("（外部工具 §E）", rows[0])


class BriefWiringTests(unittest.TestCase):
    """compose_brief stores tool_hints; print_brief prints 可用工具 rows."""

    def test_print_brief_prints_hints(self) -> None:
        sys.path.insert(0, str(SCRIPTS))
        import workflow  # noqa: PLC0415

        brief = {
            "ticket_home": "/t", "repo": "/r", "stage": "code", "risk_tier": "P1",
            "must_read": "/m", "idev_root": "/i", "with": {},
            "tool_hints": ["opencodereview — ocr review …（external-tools.md §十一）"],
        }
        run = {"feature": "demo"}
        step = {"id": "report", "kind": "review.report", "label": "l", "with": {}}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            workflow.print_brief(run, step, "idev-reviewer", 1, brief)
        text = out.getvalue()
        self.assertIn("可用工具: opencodereview", text)
        self.assertIn("可用工具说明: 这是提示不是门禁", text)

    def test_print_brief_without_hints_stays_quiet(self) -> None:
        sys.path.insert(0, str(SCRIPTS))
        import workflow  # noqa: PLC0415

        brief = {
            "ticket_home": "/t", "repo": "/r", "stage": "code", "risk_tier": "P1",
            "must_read": "/m", "idev_root": "/i", "with": {},
        }
        run = {"feature": "demo"}
        step = {"id": "run", "kind": "verify.run", "label": "l", "with": {}}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            workflow.print_brief(run, step, "idev-verifier", 1, brief)
        self.assertNotIn("可用工具", out.getvalue())


if __name__ == "__main__":
    unittest.main()
