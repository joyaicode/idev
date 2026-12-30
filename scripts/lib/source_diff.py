#!/usr/bin/env python3
"""Changed source files for the language plugins. Same scope as java_hygiene.

The diff base is the MR's target branch: an MR is source→target, and the
changed code under review is merge-base(target, HEAD)..HEAD. Resolution
order (see base_ref): IDEV_DIFF_BASE when the caller knows the target,
the remote's default branch (origin/HEAD — kafka integrates on dev-master,
not master), then the historical master/main list.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

SKIP = {
    ".git",
    "node_modules",
    "dist",
    "target",
    "vendor",
    "build",
    "generated",
    "generatedverify",
}

BASE_ENV = "IDEV_DIFF_BASE"
_FALLBACK_BASES = ("origin/master", "master", "origin/main", "main")


def _git(repo: Path, args: list[str]) -> list[str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _default_branch(repo: Path) -> str | None:
    """The remote's own default branch, e.g. origin/dev-master."""
    out = _git(repo, ["symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
    if out:
        return out[0]
    return None


def base_ref(repo: Path) -> str | None:
    """The MR target branch this diff is measured against, if any."""
    explicit = (os.environ.get(BASE_ENV) or "").strip()
    if explicit:
        if _git(repo, ["rev-parse", "--verify", "--quiet", explicit]):
            return explicit
        return None  # a named base that does not resolve is a wrong answer
    default = _default_branch(repo)
    if default and _git(repo, ["rev-parse", "--verify", "--quiet", default]):
        return default
    for base in _FALLBACK_BASES:
        if _git(repo, ["rev-parse", "--verify", "--quiet", base]):
            return base
    return None


def _merge_base(repo: Path, base: str) -> str | None:
    head = _git(repo, ["merge-base", "HEAD", base])
    return head[0] if head else None


def changed(repo: Path, suffixes: tuple[str, ...], label: str) -> tuple[list[str], str]:
    repo = repo.resolve()
    if not _git(repo, ["rev-parse", "--is-inside-work-tree"]):
        return [], "no git (0 %s)" % label
    names: set[str] = set()
    base = base_ref(repo)
    if base:
        head = _merge_base(repo, base)
        if head:
            names.update(
                _git(
                    repo,
                    ["diff", "--name-only", "--diff-filter=ACMR", "%s...HEAD" % head],
                )
            )
            scope = "diff %s...HEAD" % head[:12]
        else:
            scope = "working tree"
    else:
        scope = "working tree"
    names.update(_git(repo, ["diff", "--name-only", "--diff-filter=ACMR", "HEAD"]))
    names.update(_git(repo, ["diff", "--name-only", "--cached", "--diff-filter=ACMR"]))
    names.update(_git(repo, ["ls-files", "--others", "--exclude-standard"]))
    rels = []
    for rel in sorted(names):
        if set(Path(rel).parts) & SKIP:
            continue
        if Path(rel).suffix.lower() not in suffixes:
            continue
        if not (repo / rel).is_file():
            continue
        rels.append(rel)
    return rels, "%s (%d %s)" % (scope, len(rels), label)
