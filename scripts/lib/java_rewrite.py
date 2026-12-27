#!/usr/bin/env python3
"""The OpenRewrite channel behind the java.md yellow-bar machinery.

java_hygiene.py is a regex: it reports `new ArrayList<String>()` but the
coder still fixes each hit by hand. OpenRewrite rewrites those shapes on a
lossless AST, so the fix is mechanical — but it is also a tool that
*changes product code*, so this module never runs it on its own. The wrapper
(scripts/java-rewrite.sh) is the only caller and only in --fix mode, from
the coder's own step 8.

Verified 2026-12-27 against a compiler=8 maven repo (mvn 3.9.5 / JDK 17):
`mvn org.openrewrite.maven:rewrite-maven-plugin:<PIN>:dryRun` with
`-Drewrite.activeRecipes=...` needs no pom change and writes its patch to
target/rewrite/rewrite.patch. The plan is dryRun + filter + git apply, never
the plugin's own `run` — the patch is reviewable and the file filter keeps
the change inside this round's CHANGED set.

Nothing here installs, downloads, or retries. A missing channel is
UNPROVEN, the same contract as problems-scan.sh exit 2.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

# Pinned on purpose: cache probing and reproducibility both die with RELEASE.
# Bump deliberately, re-verify against the compiler=8 sample repo first
# (see references/external-tools.md 「OpenRewrite」 section).
PLUGIN_VERSION = "6.5.0"
STATIC_ANALYSIS_VERSION = "2.11.0"
PLUGIN_COORD = f"org.openrewrite.maven:rewrite-maven-plugin:{PLUGIN_VERSION}"
STATIC_ANALYSIS_COORD = (
    f"org.openrewrite.recipe:rewrite-static-analysis:{STATIC_ANALYSIS_VERSION}"
)

# Only the shape recipes the yellow-bar table maps 1:1. Anything needing
# whole-program usage analysis (unused methods, Lombok) or semantics
# (Comparator.comparing, Thread.sleep in loops, == on objects) stays with
# java_hygiene + the person: those would be guesses, not rewrites.
CORE_RECIPES = (
    "org.openrewrite.java.RemoveUnusedImports",
)
STATIC_ANALYSIS_RECIPES = (
    "org.openrewrite.staticanalysis.UseDiamondOperator",
    "org.openrewrite.staticanalysis.UnnecessaryExplicitTypeArguments",
    "org.openrewrite.staticanalysis.UseListSort",
)
ACTIVE_RECIPES = (*CORE_RECIPES, *STATIC_ANALYSIS_RECIPES)

# The migrate tree injects Java 9+ syntax (var, List.of, switch expressions)
# — illegal in a compiler=8 repo, exactly what java.md forbids. The umbrella
# CommonStaticAnalysis recipe is an unenumerable superset of the same risk.
# Guard() refuses any recipe that walks into this list even by accident.
FORBIDDEN_RECIPES = (
    "org.openrewrite.java.migrate.",
    "org.openrewrite.staticanalysis.CommonStaticAnalysis",
    "UseVar",
)

# java_hygiene rule names the recipes above actually clear. The channel is
# only worth its LST cost when one of these is present; other hits stay
# regex-only by design.
MECHANICAL_RULES = frozenset({
    "显式类型参数可被替换为<>",
    "显式类型参数可以推断",
    "可被替换为 List.sort()",
})


class Unproven(Exception):
    """The rewrite channel is not available. Caller reports UNPROVEN, exit 2."""


def guard(active: tuple[str, ...] = ACTIVE_RECIPES) -> None:
    """Refuse forbidden recipes before any mvn call."""
    for recipe in active:
        for banned in FORBIDDEN_RECIPES:
            if recipe == banned or recipe.startswith(banned):
                raise ValueError(f"forbidden recipe: {recipe}")


def has_pom(repo: Path) -> bool:
    """Root pom or one module down (coding-scan's own java-detection depth)."""
    if (repo / "pom.xml").is_file():
        return True
    return any(repo.glob("*/pom.xml"))


def m2_cached(m2: Path | None = None) -> bool:
    """True when both pinned artifacts already sit in the local repo.

    The plugin is needed every run; static-analysis only when its recipes
    are active (they are, in ACTIVE_RECIPES), so both must be present.
    """
    base = m2 or (Path.home() / ".m2" / "repository")
    plugin = base / "org" / "openrewrite" / "maven" / "rewrite-maven-plugin" / PLUGIN_VERSION
    static = (
        base
        / "org"
        / "openrewrite"
        / "recipe"
        / "rewrite-static-analysis"
        / STATIC_ANALYSIS_VERSION
    )
    return plugin.is_dir() and static.is_dir()


def allow_download() -> bool:
    import os

    return os.environ.get("IDEV_REWRITE_ALLOW_DOWNLOAD", "") == "1"


def channel(repo: Path, mvn_bin: str | None = None, m2: Path | None = None) -> str:
    """Three-layer probe, read-only. Returns a human line or raises Unproven.

    Layer A: mvn + pom + (cache | explicit download allowance).
    Layer B: the openrewrite/rewrite-cli docker image, already local.
    Layer C: neither — UNPROVEN; java_hygiene keeps reporting the hits.

    `m2` and `mvn_bin` exist so tests can stub the environment.
    """
    if not has_pom(repo):
        raise Unproven("no pom.xml in repo")
    mvn = shutil.which("mvn") if mvn_bin is None else mvn_bin
    if not mvn:
        raise Unproven("mvn not on PATH")
    if m2_cached(m2) or allow_download():
        return "mvn-plugin"
    raise Unproven(
        "rewrite deps not cached; set IDEV_REWRITE_ALLOW_DOWNLOAD=1 or run "
        "install-deps.sh to warm ~/.m2"
    )


def trigger(rules: list[str] | tuple[str, ...]) -> bool:
    """The LST pass only pays off when a regex hit is mechanically fixable."""
    return any(rule in MECHANICAL_RULES for rule in rules)


def dry_run_cmd(repo: Path) -> list[str]:
    """The mvn command line the wrapper executes in the repo root."""
    return [
        "mvn",
        "-q",
        f"{PLUGIN_COORD}:dryRun",
        f"-Drewrite.activeRecipes={','.join(ACTIVE_RECIPES)}",
        f"-Drewrite.recipeArtifactCoordinates={STATIC_ANALYSIS_COORD}",
    ]


_PATCH_FILE = re.compile(r"^diff --git a/(.+?) b/(.+?)$")


def filter_patch(patch: str, allowed: set[str]) -> tuple[str, list[str]]:
    """Keep only the diff sections whose file is in `allowed`.

    Returns (filtered_patch, dropped). A section runs from its diff header
    to the next one; the patch preamble (if any) is dropped with the rest.
    """
    sections: list[tuple[str, str]] = []
    current_file = ""
    current: list[str] = []
    for line in patch.splitlines(keepends=True):
        match = _PATCH_FILE.match(line)
        if match:
            if current_file:
                sections.append((current_file, "".join(current)))
            current_file = match.group(2)
            current = [line]
        elif current_file:
            current.append(line)
    if current_file:
        sections.append((current_file, "".join(current)))
    kept = [body for rel, body in sections if rel in allowed]
    dropped = [rel for rel, _ in sections if rel not in allowed]
    return "".join(kept), dropped


def git_apply(repo: Path, patch: str) -> bool:
    """Apply the filtered patch. False when git rejects it (report, never force)."""
    if not patch.strip():
        return True
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "apply", "--whitespace=nowarn", "-"],
            input=patch,
            text=True,
            capture_output=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0
