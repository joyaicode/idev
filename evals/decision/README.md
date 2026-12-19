# Decision sidecar calibration lane

模型的判断 vs. 人工标注的真值 —— 三门（工具门禁 / fanout 第二意见 /
回报内容检查）的阈值必须从这条车道出，不能照抄 TypeSafe 官方推荐值。

## 为什么必须有这条车道

本地 ollama 仿真的 confidence 是**原始 logprob 集中度，未校准**
（TypeSafe 的置信度是 RLCD/Brier 训出来的，两边不可比）。首跑
（2026-12-19，qwen2.5:14b，8 例种子语料）overall accuracy 0.500、
conf≥0.90 桶 accuracy 0.5 —— 高置信不等于高正确，这正是车道存在的
证据。扩语料、调 prompt、或换模型后重跑，曲线变了才动阈值。

## 跑法

```bash
python3 scripts/test_decision_calibration.py                          # ollama qwen2.5:14b（logprobs 读分布）
python3 scripts/test_decision_calibration.py --provider jcp           # jcp GLM-5.3-jcloud（5 票计票，上游无 logprobs）
python3 scripts/test_decision_calibration.py --accept "why"           # 曲线有据时收口
```

两种 provider 读法不同：ollama 一次采样读首 token 的 logprobs 分布；
jcp 是思考模型（content 在 reasoning 之后，`logprobs` 恒 null、`n>1`
塌成单 choice——2026-12-19 实测），改为 temperature=0 下 k=5 次独立采样
计票，票率当分布、套同一个 confidence 公式（粒度粗：k=5 档）。

- 语料：`cases/*.json`，一例一文件，`point`（tool|report）、`state`
  （gate 实际组装的原文）、`expected`（人定的选项 id）、`why`（一句话理由）。
- 输出：按 confidence 分桶的正确率（可靠性曲线）+ overall accuracy。
- `--accept` 才写 `calibration.yaml`（golden record.sh 的纪律：阈值
  变更必须有已收口的曲线背书）。

## 语料来源与扩充

两条来源：

1. **手工种子**（`tool-*` / `report-*`）：gate 三个问题的构造灰区例。
2. **真实留痕收割**（`harvest-*`）：`scripts/harvest_decision_cases.py` 扫
   产品仓 `~/go/src/coding.jd.com/**/.idev/task/*/workflow/delegations/*.yaml`，
   自动标 PASS+evidence 存在的记录为 `answered`（报告被接受 = 回答了
   brief）；FAIL/BLOCKED 与 attempt>1 的记录产出 `.REVIEW.json` 候选
   （expected 留空，人读完 raw 再标——FAIL 可能是完美回答的 brief）。
   state 组装与 gate.go CheckReport 完全同构（brief 块 + 回报块 + 同一
   截断预算）。2026-12-19 收割 12 例 answered + 1 例待审。

继续扩充：跑一遍 harvester（幂等，按 case 名去重）+ 人工标 REVIEW 候选；
灰区判据是「人能秒判」的那类；判不了的不要硬标。

## 已知结论（2026-12-19）

- **jcp GLM-5.3-jcloud（5 票计票）**：20 例（8 种子 + 12 真实收割）
  accuracy **0.950**，唯一 MISS 仍是 tool-05（改 go.mod 修构建被一致判
  compliant——模型认为合理修法，真值标 unclear 属边界例）。真实留痕的
  12 例 PASS 回报全数判对（含 review/fix/code_pass/run 四种 step）。
  conf≥0.90 桶 accuracy 0.947——jcp 的高置信基本可信，report 门
  0.50 阈值有充足头部空间。
- **ollama qwen2.5:14b（logprobs）**：8 例 accuracy 0.500（未在 20 例上
  重跑——等 REVIEW 候选标注后再一起跑）。
- 待审清零：`code_pass-1`（FAIL 回报）已人标 `answered`——FAIL 如实
  交代 5 块任务只完成第 1 块，SCOPE/CHANGED/FACTS 全对准 brief，回答
  本身对题。**21 例收口一版**（calibration.yaml，2026-12-19）：jcp
  accuracy 0.952、conf≥0.90 桶 0.952；n<40，三阈值维持默认不动。
