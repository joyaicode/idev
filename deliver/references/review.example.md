# Review（对照密封基线，不是对照心情）

feature:
baseline_revision:
by:
candidate: <受审的是哪个代码状态：已提交写 HEAD 短哈希；有未提交改动写 `工作区 +<增> -<删>，未跟踪 <n>`。审查后代码又变了，这份报告对应的是旧内容>
code_baseline: <受审差异的起点：分支或提交，如 origin/master 或上一个提交。密封基线是需求的尺，这里是代码的起点>

## I* 的四态

每条发现 `I*` 的标题带状态，机检在 `review-findings.py`（锚点/驳回理由/复现）：

- `### I1 待签收` — 报告产出时（reviewer 写）
- `### I1 已签收` — 人点头后（reviewer 改标题）
- `### I1 已解决` — review.fix 修掉且 verify 绿后（reviewer 复核改标题；coder 不改 review.md）
- `### I1 已驳回` — 人判断不修（reviewer 改标题），**下一行必须写 `驳回: <为什么不修>`** —— 没有理由的驳回下一轮会重报

一条统计：`review-findings.py stats --feature <f>` 打 `findings: <n> 签收 <n> 解决 <n> 驳回 <n> open <n>`。

## 少做（基线 item 未落地）

- item:
  evidence:

## 多做（基线外行为）

- 路径:
  处理: 删掉 / 标 UNRELATED 不改

## 基线冲突

- 无 / 有（停，等人选基线内修或 reopen）

## 编码规范（对照 `conventions/coding.md`，当轮纠正）

编号只认 `conventions/coding.md` §3.5：`P1–P19`、`C1–C40`、`R1–R7`（全表在 `coding-tables.md`）。仓内票禁止另起表号。
扫描 §1 / §2；结构调整过 §3；文首底线（至简 / 易用 / 不随意发挥 / 码如文字 / 禁止哑对象）与规范总则（膨胀 / 内聚 / 条件链 / 语法糖 / 复杂度，含 §2.4 变更级）同扫——命中同样落 `P#`/`C#`/`T#`/`F#`，不另起字段。把问题做复杂、关键路径没有异常处理或降级、无依据或绕路、平铺直叙、只有 get/set 的哑对象、说不出换来什么的文件和行，写成 `I*`。`java hygiene` 打出的 `file:line` 先写成 `I*`，根据写 java.md 那一行的提示名，不新编号。再按 §3.8 增强扫描。命中必须改掉，只记账不算过。

- 场景命中: 零命中
- 气味命中: 无（已扫）
- 纠正: 无
- 重构: 无
- 五轴: 正确性过；可读性过；架构过；安全过；性能过（每轴按下面判据查过，不是只写「过」）
  - 正确性: 边界值与异常路径（对照 verify 维度表 boundary/exception 同源）、循环不变式说得出（C33）、失败分支可达不是死代码、对外契约与实现不打架
  - 性能: 无基线写「不评（T9）」；性能票引 fast-anything 的 scan/bench 证据
  - 安全: 并发判据（[java.md](../../conventions/java.md) 并发栈指南）：锁粒度/可见性/不可变/池策略/ThreadLocal；未触及写「并发: 未触及」
- 栈指南: java8
- 对照尺: 基线 items × CHANGED 逐条对过——少做（item 声称落地、diff 无对应改动）/ 做偏（改动与方案写的路径或形态不一致）写 `I*`；无密封基线写「无基线跳过」
- 增强扫描: 已跑 coding-scan + 五轴 + 栈指南
- 审查者: idev-reviewer
- 文件与行数: 触及 1 个文件，新增 0，最长 40 行
- 扫描: problems / lang 插件 convention 0，或 `lint-fix` — 干净 / 未跑 / UNPROVEN

## 本轮允许改的路径

只许 `arch.yaml` 里 `include: true` 的文件。工作区其它脏文件列在下面，**不要动**。

- UNRELATED:

## 填写示例（勿原样提交）

- 场景命中: P1（第三次展开规则 → 静态工厂）
- 气味命中: C2（缺值省略）
- 纠正: `FooService.java:requirePlatform` — 缺 platform 改立刻 400；提取 `requirePlatform`（定位用 `file:方法名`，行号只作辅助）
- 重构: 有（预备式）
- 护栏: `FooServiceTest`
- R 条件: R1–R7 均满足
- 五轴: 正确性过；可读性命中已改；架构过；安全过；性能过
- 栈指南: java8
- 增强扫描: 已跑
- 审查者: idev-reviewer
- 文件与行数: 触及 1 个文件，新增 0，最长 40 行
- 扫描: Problems 干净


## 架构范式（T# / A#，可选节，见 conventions/canon.md §7）

- 本轮命中 `T#`：（如 T4 依赖方向、T8 快速失败；零命中写“已扫 canon §2 信号与 §4 念头，无命中”）
- 所做动作：
- `arch` 阶段 A1–A8（canon §5）：已答 / UNPROVEN 项与补证据动作
