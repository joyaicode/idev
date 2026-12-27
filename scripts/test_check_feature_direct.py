#!/usr/bin/env python3
"""check-feature.py driven directly: tier sealing, annotations, spec spellings.

The shell lanes (test/check-feature-tiers.sh, check-feature.sh) only reach
this checker through bash and a shared fixture, so a regression inside one
branch costs a whole-shell rerun to locate. This suite drives the script
itself (subprocess for main(), importlib for the pure tier constants) on a
throwaway ticket per case, so each FAIL line maps to one test.

The lane is the documented python-golden one: IDEV_BIN=off keeps
check_sealed_projection on the YAML-only path, so no Go store is needed
(the two known test/check-feature-tiers.sh failures are exactly the store
row this lane does not check; do not "fix" them here).

    python3 scripts/test_check_feature_direct.py
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
KERNEL = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "lib"))

CHECKER = HERE / "check-feature.py"

_spec = importlib.util.spec_from_file_location("check_feature_direct", CHECKER)
cf = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(cf)


def _run(repo: Path, stage: str, *extra: str) -> subprocess.CompletedProcess:
    """One check-feature run on the python-golden lane (no Go binary)."""
    env = dict(os.environ, IDEV_BIN="off")
    env.pop("IDEV_ROOT", None)
    return subprocess.run(
        [sys.executable, str(CHECKER), "--repo", str(repo), "--feature", "ex",
         "--stage", stage, *extra],
        capture_output=True, text=True, env=env, cwd=str(repo), timeout=120,
    )


def _edit(path: Path, fn) -> None:
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    fn(data)
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )


def _green_ticket(tmp: Path) -> tuple[Path, Path]:
    """The deliver/references example ticket, green at req and arch.

    Mirrors test/check-feature-tiers.sh: the examples are copied verbatim
    (they are the contract the gate reads), grill.md is closed, both lens
    rounds have reported, and deliver.yaml carries a full semantic_gate so
    the arch signoff has its priors.
    """
    repo = tmp / "w"
    root = repo / ".idev" / "task" / "ex"
    (root / "verify").mkdir(parents=True)
    (repo / ".idev" / "docs" / "spec").mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
    base = KERNEL / "deliver" / "references"
    for src, dst in (
        ("baseline.example.yaml", "baseline.yaml"),
        ("req.example.yaml", "req.yaml"),
        ("arch.example.yaml", "arch.yaml"),
        ("deliver.example.yaml", "deliver.yaml"),
        ("review.example.md", "review.md"),
        ("deliver-eval.example.md", "deliver-eval.md"),
        ("design.example.md", "design.md"),
    ):
        shutil.copy(base / src, root / dst)
    shutil.copy(KERNEL / "verify" / "references" / "plan.example.yaml",
                root / "verify" / "plan.yaml")
    (root / "grill.md").write_text(
        "convention: grilling\nfrontier: empty\nshared_understanding: true\n\n"
        "❓ **Q1** - **scope**: x\n➡️ keep\n",
        encoding="utf-8",
    )
    (repo / ".idev" / "docs" / "spec" / "ex.md").write_text("modern body\n", encoding="utf-8")
    for stage, lenses in (
        ("req-review", ("product",)),
        ("arch", ("product", "architect", "dev", "test", "ops")),
    ):
        folder = root / "review" / "lens" / stage
        folder.mkdir(parents=True, exist_ok=True)
        for lens in lenses:
            (folder / (lens + ".md")).write_text(
                "LENS: %s  FINDINGS: 0\n\n零 finding\n\nKNOWLEDGE: 3 轮\nUNPROVEN: 无\nREAD: -\n"
                % lens,
                encoding="utf-8",
            )
    _edit(root / "deliver.yaml", lambda d: d.update({
        "semantic_gate": {
            "req-review": {"passed": True, "by": "wangwei794"},
            "req": {"passed": True, "by": "wangwei794"},
            "arch": {"passed": True, "by": "wangwei794"},
            "code": {"passed": True, "by": "wangwei794"},
        },
    }))
    return repo, root


class TierConstants(unittest.TestCase):
    """The pure tier tables the sealing branches read."""

    def test_every_tier_seals_the_baseline_with_req(self) -> None:
        # SEAL_WITH_REQ is the whole tier set: no tier defers the seal to a
        # second signoff anymore. Locking the tuple keeps a new tier honest.
        self.assertEqual(cf.SEAL_WITH_REQ, ("P0", "P1", "P2"))
        self.assertTrue(set(cf.AUTO_TIERS) <= set(cf.SEAL_WITH_REQ))
        self.assertEqual(set(cf.PLAN_AUTO_TIERS), set(cf.SEAL_WITH_REQ))

    def test_agent_signoff_refuses_agents_and_blanks(self) -> None:
        # The one blacklist, via workflow_spec.is_human: an agent name or an
        # empty by can never sign, whatever people.yaml says.
        self.assertTrue(cf.agent_signoff("idev-coder"))
        self.assertTrue(cf.agent_signoff(""))
        self.assertTrue(cf.agent_signoff("idev-reviewer"))


class SealWithReq(unittest.TestCase):
    """req seals the baseline in one signoff at every tier; arch needs it sealed."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_each_tier_seals_at_req(self) -> None:
        for tier in ("P0", "P1", "P2"):
            with self.subTest(tier=tier):
                repo, root = _green_ticket(Path(self.tmp.name) / tier)
                _edit(root / "deliver.yaml", lambda d: d.update({"risk_tier": tier}))
                done = _run(repo, "req")
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertIn(
                    "baseline seals with req at %s (one signoff" % tier, done.stdout
                )

    def test_missing_tier_defaults_to_p1(self) -> None:
        repo, root = _green_ticket(Path(self.tmp.name) / "default")
        _edit(root / "deliver.yaml", lambda d: d.pop("risk_tier", None))
        done = _run(repo, "req")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("baseline seals with req at P1 (one signoff", done.stdout)

    def test_arch_still_needs_the_seal(self) -> None:
        # sealing only rides req; a later stage on an unsealed baseline
        # still refuses.
        repo, _root = _green_ticket(Path(self.tmp.name) / "arch")
        done = _run(repo, "arch")
        self.assertEqual(done.returncode, 1)
        self.assertIn("baseline.sealed is not true", done.stdout + done.stderr)

    def test_unknown_tier_is_refused(self) -> None:
        repo, root = _green_ticket(Path(self.tmp.name) / "p3")
        _edit(root / "deliver.yaml", lambda d: d.update({"risk_tier": "P3"}))
        done = _run(repo, "req")
        self.assertEqual(done.returncode, 1)
        self.assertIn("deliver.risk_tier must be P0|P1|P2", done.stdout + done.stderr)


class Annotations(unittest.TestCase):
    """A person's margin note blocks the stage until it is settled with a trail."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo, self.root = _green_ticket(Path(self.tmp.name) / "one")

    def _annotate(self, mark: str) -> None:
        # count=1: the first "goal:" in the file is the real field; a global
        # replace also hits non_goal and breaks the fixture in another way.
        text = (self.root / "baseline.yaml").read_text(encoding="utf-8")
        mutated = text.replace("goal:", "# %s: goal 这里不该这样\ngoal:" % mark, 1)
        self.assertNotEqual(text, mutated)
        (self.root / "baseline.yaml").write_text(mutated, encoding="utf-8")

    def test_open_me_annotation_fails_the_stage(self) -> None:
        self._annotate("@me")
        done = _run(self.repo, "req-review")
        self.assertEqual(done.returncode, 1)
        self.assertIn("标注未处置", done.stdout + done.stderr)
        self.assertIn("goal 这里不该这样", done.stdout + done.stderr)

    def test_settled_done_annotation_with_ledger_passes(self) -> None:
        import hashlib

        self._annotate("@done")
        note = "goal 这里不该这样"
        sha = hashlib.sha256(" ".join(note.split()).encode("utf-8")).hexdigest()
        import yaml

        (self.root / "annotations.yaml").write_text(
            yaml.safe_dump(
                {
                    "schema_version": 1,
                    "notes": [
                        {
                            "id": "A1",
                            "file": ".idev/task/ex/baseline.yaml",
                            "text": note,
                            "sha256": sha,
                            "at": "2026-12-27T10:00:00+08:00",
                            "how": "删掉缓存那一节",
                        }
                    ],
                },
                allow_unicode=True,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        done = _run(self.repo, "req-review")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("annotations settled and recorded", done.stdout)

    def test_unreadable_ledger_fails_loud(self) -> None:
        # A ledger that cannot parse must not read as "no annotations".
        (self.root / "annotations.yaml").write_text(
            "notes: [unclosed\n  - : :\n%%%\n", encoding="utf-8"
        )
        done = _run(self.repo, "req-review")
        self.assertEqual(done.returncode, 1)
        self.assertIn("标注台账读不了", done.stdout + done.stderr)


class DualSpecSpelling(unittest.TestCase):
    """Two spec spellings are reported, not merged; --repair-spec merges."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo, self.root = _green_ticket(Path(self.tmp.name) / "one")
        self.modern = self.repo / ".idev" / "docs" / "spec" / "ex.md"
        self.legacy = self.repo / ".idev" / "docs" / "specs" / "ex.md"
        self.legacy.parent.mkdir(parents=True)

    def test_legacy_body_is_reported_not_merged(self) -> None:
        self.legacy.write_text("legacy body\n", encoding="utf-8")
        before_modern = self.modern.read_text(encoding="utf-8")
        done = _run(self.repo, "req")
        self.assertEqual(done.returncode, 1)
        blob = done.stdout + done.stderr
        self.assertIn("both spec spellings exist and the legacy one has body", blob)
        # Report only: nothing was written or unlinked by the check.
        self.assertTrue(self.legacy.is_file())
        self.assertEqual(self.legacy.read_text(encoding="utf-8"), "legacy body\n")
        self.assertEqual(self.modern.read_text(encoding="utf-8"), before_modern)

    def test_empty_legacy_spelling_is_not_a_failure(self) -> None:
        self.legacy.write_text("", encoding="utf-8")
        done = _run(self.repo, "req")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_repair_spec_merges_and_the_check_goes_green(self) -> None:
        self.legacy.write_text("legacy body\n", encoding="utf-8")
        done = _run(self.repo, "req", "--repair-spec")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("spec merged -> .idev/docs/spec/ex.md", done.stdout)
        merged = self.modern.read_text(encoding="utf-8")
        self.assertIn("modern body", merged)
        self.assertIn("legacy body", merged)
        self.assertFalse(self.legacy.exists())
        # The drift the report flagged is gone: a plain check now passes.
        again = _run(self.repo, "req")
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)


if __name__ == "__main__":
    unittest.main()
