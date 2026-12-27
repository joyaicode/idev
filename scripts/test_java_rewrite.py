#!/usr/bin/env python3
"""The OpenRewrite channel degrades honestly and filters to CHANGED files.

Fixture shapes: the channel matrix (mvn/pom/cache), the forbidden-recipe
guard, the trigger rule, and the patch filter that keeps a rewrite inside
this round's changed set. No mvn ever runs here — the channel is probed
with PATH/m2 stubs, the patch filter on real diff text.

    python3 scripts/test_java_rewrite.py
"""
from __future__ import annotations

import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import java_rewrite  # noqa: E402

PATCH = textwrap.dedent(
    """\
    diff --git a/src/main/java/demo/Old.java b/src/main/java/demo/Old.java
    index fbdbee7..2d2124d 100644
    --- a/src/main/java/demo/Old.java
    +++ b/src/main/java/demo/Old.java
    @@ -8,16 +8,17 @@
    -        List<String> list = new ArrayList<String>();
    +        List<String> list = new ArrayList<>();
    diff --git a/src/main/java/demo/Untouched.java b/src/main/java/demo/Untouched.java
    index aaa..bbb 100644
    --- a/src/main/java/demo/Untouched.java
    +++ b/src/main/java/demo/Untouched.java
    @@ -1,3 +1,3 @@
    -        Map<String, String> m = Collections.<String, String>emptyMap();
    +        Map<String, String> m = Collections.emptyMap();
    """
)


class Guard(unittest.TestCase):
    def test_allowlist_passes_and_migrate_is_refused(self) -> None:
        java_rewrite.guard()  # the shipped allowlist is clean
        with self.assertRaises(ValueError):
            java_rewrite.guard(
                ("org.openrewrite.java.migrate.UpgradeToJava17",)
            )
        with self.assertRaises(ValueError):
            java_rewrite.guard(("org.openrewrite.staticanalysis.CommonStaticAnalysis",))
        with self.assertRaises(ValueError):
            java_rewrite.guard(("org.openrewrite.java.migrate.lang.UseVar",))


class Channel(unittest.TestCase):
    def test_no_pom_is_unproven(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(java_rewrite.Unproven):
                java_rewrite.channel(Path(tmp), mvn_bin="/usr/bin/true")

    def test_pom_no_mvn_is_unproven(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "pom.xml").write_text("<project/>", encoding="utf-8")
            # mvn_bin=None would shutil.which the real PATH; force the miss.
            saved = java_rewrite.shutil.which
            java_rewrite.shutil.which = lambda _n: None
            try:
                with self.assertRaises(java_rewrite.Unproven):
                    java_rewrite.channel(Path(tmp))
            finally:
                java_rewrite.shutil.which = saved

    def test_pom_mvn_no_cache_is_unproven_with_warm_hint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as m2:
            (Path(tmp) / "pom.xml").write_text("<project/>", encoding="utf-8")
            with self.assertRaises(java_rewrite.Unproven) as ctx:
                java_rewrite.channel(Path(tmp), mvn_bin="/usr/bin/true", m2=Path(m2))
            self.assertIn("IDEV_REWRITE_ALLOW_DOWNLOAD", str(ctx.exception))

    def test_pom_mvn_cache_is_mv_nplugin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as m2:
            repo = Path(tmp)
            (repo / "pom.xml").write_text("<project/>", encoding="utf-8")
            plugin = (
                Path(m2) / "org/openrewrite/maven/rewrite-maven-plugin"
                / java_rewrite.PLUGIN_VERSION
            )
            static = (
                Path(m2) / "org/openrewrite/recipe/rewrite-static-analysis"
                / java_rewrite.STATIC_ANALYSIS_VERSION
            )
            plugin.mkdir(parents=True)
            static.mkdir(parents=True)
            self.assertEqual(
                java_rewrite.channel(repo, mvn_bin="/usr/bin/true", m2=Path(m2)),
                "mvn-plugin",
            )

    def test_m2_cache_detection(self) -> None:
        with tempfile.TemporaryDirectory() as m2:
            self.assertFalse(java_rewrite.m2_cached(Path(m2)))
            for rel, ver in (
                ("org/openrewrite/maven/rewrite-maven-plugin", java_rewrite.PLUGIN_VERSION),
                ("org/openrewrite/recipe/rewrite-static-analysis", java_rewrite.STATIC_ANALYSIS_VERSION),
            ):
                (Path(m2) / rel / ver).mkdir(parents=True)
            self.assertTrue(java_rewrite.m2_cached(Path(m2)))


class Trigger(unittest.TestCase):
    def test_mechanical_rules_trigger_and_others_do_not(self) -> None:
        self.assertTrue(java_rewrite.trigger(["方法从未使用", "可被替换为 List.sort()"]))
        self.assertTrue(java_rewrite.trigger(["显式类型参数可被替换为<>"]))
        self.assertFalse(java_rewrite.trigger(["不必要的装箱", "类似的日志消息"]))
        self.assertFalse(java_rewrite.trigger([]))


class FilterPatch(unittest.TestCase):
    def test_keeps_allowed_and_reports_dropped(self) -> None:
        kept, dropped = java_rewrite.filter_patch(
            PATCH, {"src/main/java/demo/Old.java"}
        )
        self.assertIn("new ArrayList<>()", kept)
        self.assertNotIn("Untouched.java", kept)
        self.assertEqual(dropped, ["src/main/java/demo/Untouched.java"])

    def test_empty_allowed_keeps_nothing(self) -> None:
        kept, dropped = java_rewrite.filter_patch(PATCH, set())
        self.assertEqual(kept, "")
        self.assertEqual(len(dropped), 2)

    def test_real_patch_from_the_sample_repo_shape(self) -> None:
        # The verified dryRun output on the compiler=8 sample: sections are
        # header → hunks, nothing before the first header. Round-trip.
        kept, dropped = java_rewrite.filter_patch(
            PATCH,
            {"src/main/java/demo/Old.java", "src/main/java/demo/Untouched.java"},
        )
        self.assertEqual(kept, PATCH)
        self.assertEqual(dropped, [])


class Command(unittest.TestCase):
    def test_dry_run_cmd_pins_versions_and_recipes(self) -> None:
        cmd = java_rewrite.dry_run_cmd(Path("/tmp/x"))
        self.assertEqual(cmd[0], "mvn")
        joined = " ".join(cmd)
        self.assertIn(java_rewrite.PLUGIN_VERSION, joined)
        self.assertIn("-Drewrite.activeRecipes=", joined)
        self.assertIn("UseDiamondOperator", joined)
        self.assertIn("-Drewrite.recipeArtifactCoordinates=", joined)
        for banned in java_rewrite.FORBIDDEN_RECIPES:
            self.assertNotIn(banned.rstrip(".") + ".", joined.replace("-Drewrite.", ""))


if __name__ == "__main__":
    unittest.main()
