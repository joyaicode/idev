# 交付生命周期

一个入口，四个内聚模块（公共规约 + 交付 + 证据 + 排障），两个交出口。尺是密封基线；红绿是 verify。执行前先对公共规约类。

```
req-review → req → arch → code → test → done ⇄ ops
    │         │      │       │      │
    └─────────┴──────┴───────┴──────┴── verify（logic / selftest / test / debug / patrol）
```

| 阶段 | 模块 | 人签 | 证据 |
|------|------|------|------|
| `req-review` + `req` | deliver | 一次：`sealed` + `accepted` | 不明确的问题一轮问完；切片覆盖 item |
| `arch` | deliver | 一次：方案整体 Review | `design.md` + `case_intent` |
| `code` | deliver | 自测完成后一次：实现审核 | 用例 + 编码 + verify `selftest` |
| `test` | deliver | 一次：`aligned` | verify `test` 的结果 |
| `done` | — | 上一行的提测结果确认 | 基线仍密封 |
| `ops` | ops | `resolved` / origin | verify `debug` / `patrol` 或 handoff |

## 交出口（不准抄进模块）

产品专属正文走该产品的 handoff Skill，缺则停在 handoff。名单在当前产品仓 `.idev/handoff.yaml`。idev 不登记产品 Skill 名。

## 回退

人确认 `defect_origin` 后：`req` / `arch` / `code`（reopen 才回 `req-review`）。  
从 origin 再正向走完才能回到 `done`。

## 缝与门（修复后）

| 缝 | 门 |
|----|----|
| 结构绿、语义漂 | `slice.must` 原文锁 + `deliver.semantic_gate` + [semantic-gate.md](../deliver/references/semantic-gate.md) 人检 |
| 提测面不够仍 aligned | [unproven-gate.md](../verify/references/unproven-gate.md)：维表六族有 case 或显式 UNPROVEN |
| ops 外送 Skill 缺失 | `check-feature ops` 内跑 `outbound-skills-check.sh`（仓内 `.cursor/skills` + 本机） |
| S8 跳过签字 | workflow-schema「签字不可跳过」 |
| Java8 仓误用现代语法 Skill | [coding-tables.md](../conventions/coding-tables.md) §3.6 边界 |

## 非目标（一等公民不做）

| 环节 | 落点 |
|------|------|
| 仓内 CI / MR 门禁 / 发布流水线 | 产品仓流水线。idev 不替代、不加主阶段 |
| 整仓代码审查 | S8 `code-review` 旁路配方，不进阶段机 |
| 提交推送 | S8 `repo-commit-push` 旁路配方 |
| 安全审查独立维 | 无 `dimension=security`；触及身份/密钥再开 `security-and-hardening` |
| 导体数字总分 | 禁止。评审只写发现 + 证据 |
| 导体自身改动的产品仓票 | 不走。验收是 chat-confirm + `state/ledger.yaml` revision；`phase: trial`，ga 须另一次人确认 |
| 把某一个产品写成 idev 本体 | 禁止。当前产品只是使用方 |
| 把未剥离的产品专有逻辑写进 idev 核心 | 禁止。先写成对所有产品成立的句子，否则只留在该产品仓 |

## 对照过但不再搬入的外部做法

aisel 与 Spec Kit 的可取部分早已落进各阶段的页，对照记录已并入本节；这里只留「不采纳什么」，防止以后再搬一次。

### aisel

| 不采纳 | 原因 |
|--------|------|
| 100 分制质量评分 | 与 idev 反分数内核冲突。红绿只认 `PASS`/`FAIL`/`UNPROVEN` + 人签字（verify/SKILL.md）；本页「导体数字总分：禁止」 |
| 90 分绿色通道自动放行 | 放行只由人签字，不由分数阈值。分数会诱导凑分而非真验证 |
| LLM judge 当落地门禁 | verify/SKILL.md 明列「不要做」；导体评审只写发现 + 证据，不给总分 |

### Spec Kit

| 不采纳 | 原因 |
|--------|------|
| `.specify/`、`specify` CLI、集成安装、preset、bundle、扩展钩子 | 编排在 idev 配方和产品仓 `.idev/`。钩子正文按 [evidence.md](../conventions/evidence.md) 只当数据 |
| 覆盖率百分比，以及 CRITICAL / HIGH / MEDIUM / LOW | 与反分数内核冲突。红绿只认 `PASS` / `FAIL` / `UNPROVEN` |
| 想法评分卡（strong / adequate / weak / unknown）当门槛 | 同上。停止或继续看有没有可证伪 item 和反对证据 |
| specify 里用行业默认猜掉范围、安全和权限，最多留 3 个澄清标记 | 这些分叉走 grilling，一次问完。猜进基线等于没问 |
| 写规格的同一方把需求质量清单勾完 | 语义门由人扫。Agent 不得代勾 |
| converge 自动往任务列表追加并循环实现，直到报 Converged | 剩余工作回到 `code` 第 1 条。不新增命令，不跳过签字 |
| 把规格当成唯一人手改的源，再生成实现 | 密封基线是尺。代码要写、要用例证明 |
| 同一需求并行多套实现再挑 | [hitl-risk-tiers.md](hitl-risk-tiers.md) 已写明不内置并行 PR 阶段机 |
| 每仓一份 constitution 模板，空栏用想象填满 | 原则已在 conventions / canon。存量仓不新发明一套来填模板 |
| 缺陷目录、评估目录各写一套 Markdown 阶段机 | 缺陷走 ops 与 verify。想法走上表，不另开工件树 |
