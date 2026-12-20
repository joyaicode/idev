#!/usr/bin/env python3
"""One-way risk SIGNAL in check-feature.py, as a permanent suite.

Bidirectional case law (plan-schema「双向用例」, ch07 L659 pairing): a
plan that fixes a behavior must carry both polarities — correctness
(should now fail) and compat (must stay green). The machine-checkable
half fires a SIGNAL when all cases are correctness, none compat, and
the goal reads as fixing/changing.

1. all-correctness plan on a fixing goal -> SIGNAL one-way risk
2. same plan plus a compat case -> no signal
3. all-correctness on an additive goal (no fix words) -> no signal
"""
import subprocess
import sys
import tempfile
from pathlib import Path


def run_stage(files: dict, stage: str = "test") -> str:
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        for rel, content in files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "scripts/check-feature.py", "--repo", str(root), "--feature", "f1", "--stage", stage],
            capture_output=True, text=True,
        )
        return proc.stdout + proc.stderr


BASE = """schema_version: 1
goal: 修复登录重定向丢失 query 参数的问题
baseline_items:
  B1:
    text: 重定向保留 query
    dimension: correctness
  B2:
    text: 已登录用户不受影响
    dimension: compat
"""

REVIEW = "# review\n\n## 方案\nx\n\n## 契约\nx\n\n## 影响面\nx\n\n## 回退\nx\n"
REQ = "schema_version: 1\nbaseline_revision: r1\n"


def plan(cases_yaml: str) -> str:
    return (
        "schema_version: 1\nmode: test\n"
        "goal: 修复登录重定向丢失 query 参数的问题\ncases:\n" + cases_yaml
    )


ONE_WAY = plan("""  - id: c1
    slice_id: s1
    baseline_item_id: B1
    dimension: correctness
    runner: {kind: go-test, module: ./x, selector: TestQuery}
""")

TWO_WAY = plan("""  - id: c1
    slice_id: s1
    baseline_item_id: B1
    dimension: correctness
    runner: {kind: go-test, module: ./x, selector: TestQuery}
  - id: c2
    slice_id: s1
    baseline_item_id: B2
    dimension: compat
    runner: {kind: go-test, module: ./x, selector: TestKeeps}
""")

GOAL = "修复登录重定向丢失 query 参数的问题"
files1 = {
    ".idev/task/f1/baseline.yaml": BASE + "sealed: true\n",
    ".idev/task/f1/verify/plan.yaml": ONE_WAY,
    ".idev/task/f1/req.yaml": REQ,
    ".idev/task/f1/review.md": REVIEW,
    ".idev/task/f1/deliver.yaml": "schema_version: 1\nsemantic_gate:\n  req-review: {passed: true, by: wangwei794}\n  req: {passed: true, by: wangwei794}\n  arch: {passed: true, by: wangwei794}\n  code: {passed: true, by: wangwei794}\n",
    ".idev/task/f1/arch.yaml": "schema_version: 1\ncase_intents:\n  - id: ci1\n    slice_id: s1\n    baseline_item_id: B1\n    dimension: correctness\n",
    ".idev/task/f1/design.md": "# design\n\n## 目标\nx\n\n## 方案\nx\n\n## 契约\nx\n\n## 影响面\nx\n\n## 回退\nx\n\n## 用例\nx\n",
}
out1 = run_stage(files1)
assert "one-way risk" in out1, "case 1: expected SIGNAL, got:\n" + out1

files2 = dict(files1)
files2[".idev/task/f1/verify/plan.yaml"] = TWO_WAY
out2 = run_stage(files2)
assert "one-way risk" not in out2, "case 2: two-way plan must not signal:\n" + out2

ADD = "新增导出报表入口"
files3 = dict(files1)
files3[".idev/task/f1/baseline.yaml"] = BASE.replace(GOAL, ADD) + "sealed: true\n"
files3[".idev/task/f1/verify/plan.yaml"] = ONE_WAY.replace(GOAL, ADD)
out3 = run_stage(files3)
assert "one-way risk" not in out3, "case 3: additive goal must not signal:\n" + out3

print("one-way risk signal: 3/3 PASS")
