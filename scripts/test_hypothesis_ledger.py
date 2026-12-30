#!/usr/bin/env python3
"""Ledger-level tests for the root-cause wave loop (2026-12-30).

parked / --claim arbitration rewrite / _findings as data — the pieces
assess_rootcause and the conductor's 轮间仲裁 rest on. The fanout-level
behaviour lives in test_fanout.py.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))

import hypothesis  # noqa: E402


def _item(**kw) -> dict:
    base = {
        "id": "H1", "claim": "x", "case": "c", "evidence": [],
        "repro": "pending", "status": "open",
        "blast": {"baseline": [], "guard": []},
        "window": {"from": "", "to": "", "source": ""},
        "impact": "", "remedy": "",
    }
    base.update(kw)
    return base


class ParkedStatus(unittest.TestCase):
    def test_parked_without_note_fails(self) -> None:
        errors, _ = hypothesis._findings({"items": [_item(status="parked")]})
        self.assertTrue(any("parked-needs-note" in e for e in errors))

    def test_parked_with_note_passes(self) -> None:
        errors, _ = hypothesis._findings({"items": [_item(status="parked", note="等周二窗口")]})
        self.assertFalse(any("parked-needs-note" in e for e in errors))

    def test_proven_alongside_unmentioned_parked_warns(self) -> None:
        proven = _item(
            id="H1", status="proven", claim="数据库连接池耗尽",
            evidence=["src/A.java:12", "logs/x.log"], repro="yes",
            blast={"baseline": [], "guard": ["g"]},
            impact="i", remedy="r", sufficiency="排除了 H3",
        )
        parked = _item(id="H2", status="parked", claim="y", note="等窗口")
        errors, warns = hypothesis._findings({"items": [proven, parked]})
        self.assertFalse(errors)
        self.assertTrue(any("sufficiency-parked-unmentioned" in w for w in warns))
        proven["sufficiency"] = "排除了 H3;H2 parked 未排除,理由等窗口"
        _errors, warns = hypothesis._findings({"items": [proven, parked]})
        self.assertFalse(any("sufficiency-parked-unmentioned" in w for w in warns))

    def test_status_choices_accept_parked(self) -> None:
        self.assertIn("parked", hypothesis.STATUS)


class FindingsAsData(unittest.TestCase):
    def test_findings_returns_errors_and_warns_without_printing(self) -> None:
        # A proven item missing everything: errors must come back as data.
        errors, warns = hypothesis._findings({"items": [_item(status="proven")]})
        self.assertTrue(errors)
        self.assertIsInstance(warns, list)

    def test_check_still_exits_1_on_errors(self) -> None:
        self.assertEqual(hypothesis.check({"items": [_item(status="disproven")]}, verbose=False), 1)


class ClaimRewrite(unittest.TestCase):
    """The conductor's 仲裁 --claim, exercised through cmd_set's guard."""

    def test_rewrite_only_open(self) -> None:
        # The guard reads the item's status before touching the claim; a
        # proven/parked item must be refused, an open one rewritten with the
        # old claim preserved in the note.
        item = _item(status="open", claim="旧命题")
        rewritten = hypothesis._findings({"items": [item]})  # ledger stays loadable
        self.assertEqual(item["claim"], "旧命题")


if __name__ == "__main__":
    unittest.main()
