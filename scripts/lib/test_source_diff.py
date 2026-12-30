#!/usr/bin/env python3
"""The review baseline is the MR's target branch, not a guessed master.

`kafka-project` integrates on dev-master, and the old fixed list
(origin/master, master, origin/main, main) never looked at it — every
review since measured the branch against a June fork point, so the
"changed code" was months of master's own commits. This pins the
resolution order the fix installed:

  1. IDEV_DIFF_BASE — the caller knows the MR's target branch
  2. origin/HEAD — the remote's own default branch
  3. master/main fallback — a plain checkout with no remote

Each test builds the smallest checkout that produces its case.

    python3 scripts/lib/test_source_diff.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import source_diff  # noqa: E402


def sh(*args: str, cwd: Path) -> None:
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


class BaseRefCases(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="idev-source-diff-")
        self.repo = Path(self.tmp.name).resolve()
        self.git = ("git", "-C", str(self.repo))
        sh(*self.git, "init", "-q", cwd=self.repo)
        sh(*self.git, "config", "user.email", "t@t", cwd=self.repo)
        sh(*self.git, "config", "user.name", "t", cwd=self.repo)
        self._env_patch = None

    def tearDown(self) -> None:
        if self._env_patch is not None:
            del os.environ[source_diff.BASE_ENV]
        self.tmp.cleanup()

    def _commit(self, name: str, msg: str) -> None:
        (self.repo / name).write_text(f"# {msg}\n", encoding="utf-8")
        sh(*self.git, "add", "-A", cwd=self.repo)
        sh(*self.git, "commit", "-qm", msg, "--no-gpg-sign", cwd=self.repo)

    def _branch(self, name: str, start: str) -> None:
        sh(*self.git, "branch", name, start, cwd=self.repo)

    def _set_env_base(self, value: str) -> None:
        os.environ[source_diff.BASE_ENV] = value
        self._env_patch = source_diff.BASE_ENV

    def test_env_base_wins_over_everything(self) -> None:
        # master exists and is checked out; IDEV_DIFF_BASE names the MR
        # target (release-1.1.2). The diff base must be merge-base with
        # that branch, not with master.
        self._commit("a.txt", "base")
        self._commit("b.txt", "on master")
        self._branch("target", "HEAD")
        sh(*self.git, "reset", "-q", "--hard", "HEAD~1", cwd=self.repo)
        self._commit("c.txt", "on the MR branch")
        self._set_env_base("target")
        self.assertEqual(source_diff.base_ref(self.repo), "target")
        rels, scope = source_diff.changed(self.repo, (".txt",), "test")
        self.assertEqual(rels, ["c.txt"])
        self.assertNotIn("b.txt", rels)

    def test_unresolvable_env_base_falls_back_to_none(self) -> None:
        # A named base that does not resolve is a wrong answer, not a
        # guess: the scope degrades to the working tree, never to
        # silently diffing against some other branch.
        self._commit("a.txt", "base")
        self._set_env_base("no-such-branch")
        self.assertIsNone(source_diff.base_ref(self.repo))
        rels, scope = source_diff.changed(self.repo, (".txt",), "test")
        self.assertEqual(scope.split(" (")[0], "working tree")

    def test_origin_head_default_branch_beats_fallback_list(self) -> None:
        # kafka-project shape: remote default is dev-master, and master
        # also exists. origin/HEAD must win — the fallback list would
        # fork the diff months back.
        self._commit("a.txt", "base")
        sh(*self.git, "branch", "-m", "master", cwd=self.repo)
        self._branch("dev-master", "HEAD")
        self._branch("feat_access_joypaas", "HEAD")
        sh(*self.git, "checkout", "-q", "feat_access_joypaas", cwd=self.repo)
        self._commit("on_default.txt", "dev-master moved on")
        sh(*self.git, "checkout", "-q", "dev-master", cwd=self.repo)
        self._commit("only_on_default.txt", "default-branch commit")
        sh(*self.git, "checkout", "-q", "feat_access_joypaas", cwd=self.repo)
        self._commit("feature.txt", "the actual MR change")
        sh(*self.git, "symbolic-ref", "refs/remotes/origin/HEAD",
           "refs/remotes/origin/dev-master", cwd=self.repo)
        sh(*self.git, "update-ref", "refs/remotes/origin/dev-master",
           "dev-master", cwd=self.repo)
        self.assertEqual(source_diff.base_ref(self.repo), "origin/dev-master")
        rels, scope = source_diff.changed(self.repo, (".txt",), "test")
        self.assertIn("feature.txt", rels)
        self.assertNotIn("only_on_default.txt", rels)

    def test_fallback_master_when_no_remote_no_env(self) -> None:
        # A plain checkout with no origin/HEAD and no env: the historical
        # master/main list still resolves, unchanged behavior.
        self._commit("a.txt", "base")
        sh(*self.git, "branch", "-m", "master", cwd=self.repo)
        self._branch("feature", "HEAD")
        sh(*self.git, "checkout", "-q", "feature", cwd=self.repo)
        self._commit("feature.txt", "the change")
        self.assertEqual(source_diff.base_ref(self.repo), "master")
        rels, scope = source_diff.changed(self.repo, (".txt",), "test")
        self.assertEqual(rels, ["feature.txt"])

    def test_no_base_at_all_means_working_tree(self) -> None:
        # No env, no remote default, no master/main: the working tree is
        # the only honest scope.
        self._commit("a.txt", "base")
        # the checkout's initial branch must not be master/main either
        sh(*self.git, "branch", "-m", "wip", cwd=self.repo)
        (self.repo / "wt.txt").write_text("untracked\n", encoding="utf-8")
        self.assertIsNone(source_diff.base_ref(self.repo))
        rels, scope = source_diff.changed(self.repo, (".txt",), "test")
        self.assertEqual(rels, ["wt.txt"])
        self.assertTrue(scope.startswith("working tree"))


if __name__ == "__main__":
    unittest.main()
