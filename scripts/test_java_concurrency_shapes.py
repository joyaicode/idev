#!/usr/bin/env python3
"""The two concurrency shapes from java.md's 并发栈指南, each with a negative.

A detector that fires on ordinary code would drown the advisory report
(failure-modes.md 三), so the negatives are the point: block-level
synchronized is the sanctioned shape, and tests are allowed to spin
helper threads.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "plugin"))
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import java_inspect as ji  # noqa: E402


SRC_MAIN = "svc/src/main/java/Svc.java"
SRC_TEST = "svc/src/test/java/SvcTest.java"


class ConcurrencyShapes(unittest.TestCase):
    def test_method_level_synchronized_hits(self) -> None:
        src = "public class Svc {\n    public synchronized void doWork() { }\n}"
        hits = ji.concurrency_hits(src, SRC_MAIN)
        self.assertEqual(len(hits), 1)
        self.assertIn("synchronized", hits[0][2])

    def test_static_sync_factory_hits_too(self) -> None:
        src = "public class S {\n    static synchronized Foo make() { return new Foo(); }\n}"
        self.assertEqual(len(ji.concurrency_hits(src, SRC_MAIN)), 1)

    def test_block_level_synchronized_passes(self) -> None:
        src = (
            "public class B { private final Object lock = new Object();"
            " void m() { synchronized (lock) { } } }"
        )
        self.assertEqual(ji.concurrency_hits(src, SRC_MAIN), [])

    def test_bare_thread_hits_in_main(self) -> None:
        src = "public class S { void s() { Thread t = new Thread(() -> r()); t.start(); } private void r() { } }"
        hits = ji.concurrency_hits(src, SRC_MAIN)
        self.assertEqual(len(hits), 1)
        self.assertIn("new Thread", hits[0][2])

    def test_tests_stay_out(self) -> None:
        src = "public class T { public synchronized void w() { } void s() { new Thread(() -> {}).start(); } }"
        self.assertEqual(ji.concurrency_hits(src, SRC_TEST), [])

    def test_masked_hits_do_not_count(self) -> None:
        src = (
            "public class C {\n"
            "    // public synchronized void old() {}\n"
            '    String s = "new Thread(";\n'
            "    void m() { }\n"
            "}\n"
        )
        self.assertEqual(ji.concurrency_hits(src, SRC_MAIN), [])

    def test_wired_into_inspect_text(self) -> None:
        src = "public class S {\n    public synchronized void w() { }\n}"
        all_hits = ji.inspect_text(src, SRC_MAIN)
        self.assertTrue(any("synchronized" in h[2] for h in all_hits))


if __name__ == "__main__":
    unittest.main()
