# L3 旁路复现（promote 证据）

- 日期：2026-12-27
- 复现者：idev 导体（复现由人确认 promote）

## 场景构造

临时目录建 `test_skip_demo.py`：一条真用例 + 一条 `@unittest.skipUnless(HAVE, "cassandra driver not installed")` 的用例，本机没装该驱动 → 触发条件 skip。

## 复现结果（结尾行）

```
Ran 2 tests in 0.000s

OK (skipped=1)
```

对照：把 `unittest.main()` 换成 `-m unittest <file>` 的非 discovery 调用，同一文件以 `FAILED (errors=1)` 收尾——调用方式不同，被跳过的路径不同。**「OK」本身不区分两种结局，skipped 计数在 OK 的上一行，不读它就把未验证当成了通过。**

## 行动核对（L3 的 action 逐条走通）

1. 「看到 OK 先读 skipped 计数」→ 本次 OK 行带 `(skipped=1)`，读到。
2. 「对照被 skip 的用例名是不是正要验证的那几条」→ `test_needs_driver` 正是模拟「正要验证」的那条；用 `-v` 重跑可见 `test_needs_driver ... skipped`。是 → 按行动要换解释器或写「未验证」，不记成已修复。本次为复现，记「未验证 test_needs_driver」。
3. not_when 边界：另一套 skipped=0 且跑完全程的输出（scripts/test_lessons.py 实测 `Ran 7 tests ... OK`，无 skipped 后缀）→ 该条不适用，验证 not_when 成立。

## 结论

L3 在独立初始状态上复现，最终状态与行动描述一致。promote 后此文件即 repro 证据。
