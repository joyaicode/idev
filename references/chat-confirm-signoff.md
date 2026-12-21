# 停问与签字（唯一权威页）

什么时候停下来问人、问完怎么记，只在本页。其它页只留一行指针；与本页冲突以本页为准。

工作按阶段往下走。

- **需求、设计**：把目标、边界、方案、契约和还缺的信息摊开，和人对齐认知。有矛盾、冲突、不合理或不清楚，停下来讨论，对齐后继续。
- **编码及之后**：阶段开始按该阶段规范做，阶段结束按验收自检。达不到就自己找出问题并改到通过，然后进入下一阶段。
- **任何阶段**：矛盾、冲突、不合理或不清楚才停。对齐后继续。

检查过了、认知已经对齐，就写下这一关，并在同一轮接着做。不要人说确认、通过或继续，也不要人再输口令、短码或关键字。这种点头不改变后面怎么做。

## 询问原则

停下来问人，只因为下面三种之一：

1. **做了就撤不回来，或者会影响别人**：推送、发布、生产写、回退远端、删除别人的东西。
2. **几个选择通向不同的方向，而且写不出推荐**。写得出推荐就按推荐做，并在本轮回复里写明选了什么、为什么。
3. **缺一样只有人知道的信息**，没有它下一步做不了。

除此之外都不问：有推荐的方案选择按推荐做；要不要落地、要不要继续，直接做；检查是否通过以检查结果为准；提交到本地分支，做完就提交。idev 自己的机制也不问：开不开票、用哪张票、新需求还是小改、走哪个场景或配方、文件放在哪个目录，这些由导体按判据决定并写明，人不需要了解它们。本地提交可以撤回，推送才影响别人，所以提交不等点名，推送每次都要人点名。

一个人做端到端时没有换人这回事：同一个岗位的人不必再确认自己刚才对齐过的内容。编制是一个人且 `drive_mode` 为 `auto` 时，中间各关按机检登记（见「solo 端到端」）。

**判断一次问不问，只问一句：这一步不等人决定，是不是就进行不下去了。** 是，才问；不是，就按推荐做完，在回复里写明选了什么。「不等人决定也做得下去」的典型：加不加一条机检、要不要接着做下一轮、两次尝试之间、一句话有两种理解而其中一种明显更合理、重试一次失败的网络请求。这类问题问出来，人只能回「确认」或「按推荐」，不产生任何决策。人回「确认」「按推荐」「同意」这类话，是在为一件已经做完或本可自己做的事补一句仪式，不是在做决策；同一个会话里出现两次，第三轮起同类的事不再问。

解封、回退、promote、生产写、`git push`、经验入库仍要点名那件事。这些不是交付确认。

**判断一次问不问，只问一句：这一步不等人决定，是不是就进行不下去了。** 是，才问；不是，就按推荐做完，在回复里写明选了什么。「不等人决定也做得下去」的典型：加不加一条机检、要不要继续下一轮、两次尝试之间、含义有两种理解而其中一种明显更合理、重试一次网络失败。这类问出来，人只能回「确认」或「按推荐」，不产生任何决策，只是仪式。人连续两次回的都是「确认」「按推荐」，就说明上一轮本不该问，第三轮起不再问同类的事。

**签字只认两种：对话里的确认用语，或机检。** 导体不为签字打开终端门禁（不主动执行 `idev gate request`），也不让人「在输入框里执行这一行」来批准或签字。人在对话里说了确认用语，就用这句原话登记。终端批准只在人自己选择时可用，不是导体可以要求的步骤。要人点名的是那件事（推送、发布等），说清要做什么即可，不替人写好命令让人照抄。

审查签收、实现审核、测试结果确认、文档定稿都不是停点。`next` 打出 `DECISION`，或这一步以及它前面的步骤还有未答的矛盾、冲突、不清楚，才停下来问。`GATE pass` 就记下并继续。`by` 写名单里担任这一关的人；只有一个人就写这个人，不问。

## 驱动模式（`drive_mode`）

`assisted`（默认）与 `auto`。看 `session-context` 的 `DRIVE` 行，或：

```bash
python3 scripts/drive-mode.py show [--repo <仓>]
python3 scripts/drive-mode.py set auto [--repo <仓>] [--by <人>]   # 会话覆盖
python3 scripts/drive-mode.py set assisted …
python3 scripts/drive-mode.py clear …                             # 去掉会话覆盖
```

优先级：会话 `.idev/drive-mode.yaml`（无产品则内核 `state/drive-mode.yaml`）→ 产品 `.idev/workflow-defaults.yaml` 的 `drive_mode:` → `assisted`。

| 模式 | 行为 |
|------|------|
| `assisted` | 现有规则。停问前跑 `process-eval.py stop`；`now=CORRECT` 不问。决策包 CTA 只接受选项号或 `按建议` |
| `auto` | 决策包**已写出推荐**时，B 类信号、grilling frontier、`scope_debt.pending`、需求/架构认知分叉（含 P0）以及带推荐的普通停问默认采纳：`workflow.py decide … --all-open --source auto --recommend <档>`；`by` 仍写编制真人。不停问。回报在 **PASS** 下盖 `RECOMMEND:` / `AI 建议:`（不含裸「建议:」）时，`land` / `next` / `record` / `step` / `delegate` 直接代决（quote=`auto:recommend`）；**仅** `[承重]` 且 PASS、无盖章时默认档 `1`（quote=`auto:default-accept`；`[承重]` 文中的「生产/回退」不算硬停；混合批次逐条跳过硬停）。FAIL/BLOCKED 不代决。原话「按建议 / 听你的」→ `nudge` `adopt-recommend`。`start` 顺带 solo/settle/槽位自填（含 `with.scope`）；缺槽位打 `param` 指引。原话「开启自动模式」走 `nudge.py`。另自动：feedback none；`scope_debt.pending`→recommend。硬停 / 决策闸 / `BLOCKED` / `ARTIFACT` 仍问 |

**永不代决（两档相同）：** 回退 origin / promote / 生产写 / `git push` / 经验入库；配方里的决策闸（`--decision`，如提交推送与自进化落地）；推荐缺失；证据冲突到写不出唯一推荐。解封 / 打开基线在 `solo_e2e` 下可代决（见上节），其余档位照旧硬停。

自动代决写入 `decisions.yaml` 的 `source: auto`、`overturned: false`。人后来推翻时把该条改成 `overturned: true` 并补人答。周审计与 `ticket-metrics` 计 `DRIVE_AUTO` / `DRIVE_AUTO_OVERTURN`（不进 `HARD_COUNT`）；推翻多了就收紧 `auto`，不凭感觉加停点。

### solo 端到端（`solo_e2e`，终审一次）

编制 `solo` 且 `drive_mode=auto` 时（`drive_mode.solo_e2e()`，两轴都是既有件，不新增第三档模式）：一个人执行端到端交付，**中间不停**。

- **P0 阶段闸机检过闸**：`auto_tiers` 不含 P0 的 human.gate（deliver-next 阶段关、test-pack gate-result、dev-selftest / dev-logic / dev-prove / patrol-replay / code-review 的 gate-plan），档位白名单视同含 P0——机检三条件（0 FAIL / 无 SIGNAL / 无未答信号）一条不少，过则 `record AUTO`。两轨分离不动：票字段层 `by` 仍是真人名。
- **解封可代决**：`SOLO_RELAXABLE_HOLDS`（解封/解除密封/启封/开封/unseal/打开基线/reopen 的中英文词组）在 solo_e2e 下不再是硬停——有推荐就 `decide --source auto`。回退 origin / promote / 生产写 / `git push` / 经验入库**永不放宽**。
- **推荐缺失不空手停问**：PASS 且仅 `[承重]` 默认档 `1`；证据冲突写不出唯一推荐时并进一次 grilling 问全，不单独停。
- **终审是唯一停点**：`deliver.yaml` `stage: done` 且 `aligned: true` 后，`session-context` 打 `FINAL_REVIEW` 行（终审包：各阶段 gate 检查日志、decisions.yaml 的 auto 代决、review.md 审查处置、红绿计数、未做不可逆清单）。人整体审或点名阶段深审；推翻用 `record FAIL` / `reopen` / `decide` overturned，推翻计数照常回灌收紧。
- **grilling 只由真实卡点触发**：frontier 非空、`[承重]` 假设、`BLOCKED(logic)`、证据冲突。阶段推进、签字、向下执行本身不触发；触发时按编制一次列全。
- **旁路配方不变**：code-review 的 gate-report（I* 人签）、repo-commit-push / self-evolve-review 决策闸、STAGE_HANDOFF（流程边界）照旧。

## 编制：先认人岗，再决定怎么问

当前工程里谁担任哪个岗位，先认出来，再决定这一轮问谁、问多少。岗位是产品、设计、架构、开发、测试、交付、排障。认法只在 `scripts/staffing.py`（`session-context` 打出一行 `STAFFING`）。

| 读到的 | 模式 | 这一轮怎么问 |
|--------|------|----------------|
| `.idev/staffing.yaml` 里全部岗位落在同一个人 | `solo` | 七个视角一次列全，问这一个人 |
| 岗位落在两个以上的人 | `collaborative` | 只问 `hold` 里当前这个人的岗位。`wait` 里别人的岗位列成「待」，不向当前这个人问，也不为此再开一轮 |
| 产品 `.idev/people.yaml` 只有一个人，没有岗位文件 | `solo` | 这个人兼任七岗。不问「你是哪个角色」 |
| 产品名单有两个人以上，还没有岗位文件 | `unassigned` | 只问一次岗位表（同一人兼任就各岗填同一人）。写完 `staffing.py write` 之前不签字，不再拆开问。`drive_mode=auto` 且能认出当前对话人（在名单内或 git 用户）时，自动 `write --solo` 该人，打出 `DRIVE_AUTO staffing=solo` |
| 产品没有名单 | 回落内核 `config/people.yaml` | 内核只有一个人时视为兼任。内核也没有人、git 用户名是人，则视为这一个人 |

产品名单不并入内核名单。内核名单只在产品还没写名单时，表示当前操作的人。

判据已经能唯一得出结论的，直接做并留痕，不开讨论。事实能从代码和工件里查到的，不设成题。需求、设计在认知对齐且检查通过后落笔。编码及之后验收通过就落笔；验收不过先改到通过。解封、回退、promote、生产写、push、经验入库仍要点名。矛盾、冲突、不合理或不清楚，书面判据给不出唯一结论时，并进上面这一轮。

一次讨论把当前这个人能答的未决问题按他持有的视角列全，放在同一条消息里。他持有的视角没有未决就写「无未决」。挂在本题选项上的后续写成「若第 n 题选 a，则…」，放在同一轮。没有未决就不问。只有回答打开了这轮没有写到的新分叉，才再开一轮。交付阶段不在这轮之外再要一句确认。

`record PASS` 在编制是 `collaborative` 时拒绝不在该闸岗位上的人。`solo` 不另加这层。岗位还没写明时，任何人的签字都先被拒绝，直到岗位文件落地。

## 档位 ↔ 停问点

`risk_tier` 写在 `<票目录>/deliver.yaml`（人定，缺省 P1）。

交付主路径不为点头停。对齐过的问答才是落笔条件；一句确认不是。

| 点 | 所有档位 |
|----|----------|
| 需求通过 → `baseline.sealed` + `req.accepted` | 认知已对齐、检查通过且 frontier 空，同时写密封和拆解。还有矛盾、冲突或不清楚就不写 |
| 架构通过 → `arch.accepted` | 方案和还缺的信息已经摊开，没有未决分叉、矛盾、冲突或不清楚，写架构通过并进入 `code` |
| 实现审核 → `semantic_gate.code` | 用例、编码、自测做完。验收不过就自省改到通过，然后写这一关并进入提测。lite-change 的 gate-review 在 P0–P2 机检自动过（判据见 AUTO 节） |
| 提测结果 → `deliver.aligned` | 提测验收通过就写 `aligned` 并 `done`。不过就改到通过。test-pack 的 gate-result 在 P1/P2 机检自动过 |
| 阶段关（deliver-next gate） | 检查通过、无信号即写。P1/P2 机检自动过（`auto_stage: current`）；P0 与有信号时停下问人 |
| verify plan → `plan.accepted` | 无 `SIGNAL` → `AUTO`（含 P0）。有 `SIGNAL` 留到实现审核一起答，不提前停 |
| 审查报告（code-review gate-report） | **人签**：人看 I* 清单后过。报告确认是信息层，机检代过会让人没看过报告就改代码——不设 AUTO |
| ops 分类 | B，所有档位：`kind` 拿不准时执行者回 `BLOCKED(logic)` |
| 环境 / 产物 | B，所有档位：`ARTIFACT: UNKNOWN` |
| ops `resolved` | 账本收敛（有证成根因、无 open）就写。没收敛是 B，答完再写 |
| origin 回退 / 解封基线 | 所有档位，回复里要点名那件事 |
| `promote` / 生产写 / `git push` | 所有档位，人要点名 |
| lessons 候选 → 权威 | 所有档位，人要点名 |
| 文档配方（docs-feature / docs-contract） | 产物写完即 done，无 gate 步（写完即过的仪式闸已删） |

先起草、自测、写报告。检查过了才写这些字段。promote、生产写仍等人点名。
不可逆动作在任何档位都不降级。降档的依据是周审计里「`AUTO` / `[非承重]` / `drive_mode=auto` 代决后被推翻」的次数，不是感觉。

## B 类：信号

矛盾、冲突、不合理、不清楚，就是下面这些信号。对齐后继续。编码及之后的验收不过，先改到通过，不另开一轮点头。

| 信号 | 从哪来 |
|------|--------|
| `BLOCKED(logic)` | 任一执行者回报 |
| `ASSUMED: [承重] …` | 回报；每条假设以 `[承重]` / `[非承重]` 开头，或整行写「无」（`assumption-tagged` 机检） |
| `ARTIFACT: UNKNOWN` | idev-ops 回报 |
| grill `frontier` 非空、`objections` 非空、baseline-conflict | `grill.md`、`baseline.yaml` |
| 方案分叉未决 | `arch.yaml` |
| 影响范围内的既有问题 | 判据在 `deliver/SKILL.md`。两条都能用证据判定时直接写 `scope_debt.decision`（`mark` 或 `fix-first`），不问。行数 `UNPROVEN`、分不开定不了、或重大缺陷定不了时才 `pending`，并进当前这个人的决策包。选项只有先修、本次不修。一条都没有时 `mark` |
| 残留 `UNPROVEN` 需人接受风险 | verify `report.md`；plan 阶段 `check-feature verify-plan` 打印 `SIGNAL` |
| plan 有不从基线 1:1 派生的用例 | `check-feature verify-plan` 打印 `SIGNAL` |
| 有界修复红线命中 | `hypothesis.py check` |
| `check-feature` / `stage-gate` 修一次后仍 FAIL | 脚本退出码 |

前三行由 `delegation.py write` 算出，写进委派留痕的 `signals` 并打印 `SIGNAL …`。该步有未答信号时 `workflow.py record <step> PASS` 拒收。

用例计划上的 `SIGNAL` 不单独停。留到实现审核，和这次审核一起答。架构通过之后、自测完成之前，不为计划再请一次签。

人答了就记：

```bash
workflow.py decide <step> --feature <f> --signal "<SIGNAL 原样>" \
  --question "<一句话问题>" --options "1 … / 2 …" --recommend "1" \
  --answer "<结论>" --quote "<人的原话>"
```

`drive_mode=auto` 且已有推荐时：

```bash
workflow.py decide <step> --feature <f> --signal "<SIGNAL 原样>" \
  --question "<一句话问题>" --options "1 … / 2 …" --recommend "1" \
  --answer "1" --quote "auto:recommend" --source auto
```

只追加到 `<票目录>/decisions.yaml`。有效回答是选项号或针对问题的自由文本。`继续` / `验收` / `ok` / `好` 不选任何东西：`decide` 拒收，不记回答，不再问一次，决定保持原样。留痕里没有的信号拒收。`decide` 本身不写签字字段。同一句如果也是当前这一步的对齐，导体接着 `record`，不再向人要第二句。`--source auto` 时 `answer` 必须等于 `--recommend`，`quote` 必须以 `auto:` 开头。

## 决策包（每次停问唯一格式）

```
【需要你决定】<停问点>  risk_tier=<P0|P1|P2>
编制: <STAFFING 行>
触发: <A 类闸名 | B 类信号 + 出处路径>
方案: <这一步的图，短>
问题:                          # 没有未决就整段不写，不编题
  1. <一句话问题>  选项: a) … b) …  AI 建议: a，因为 …
  若第 1 题选 b，则这幅图不成立，改方案，不落笔。
证据: check-feature=<…>  stage-gate=<…>  PASS/FAIL/UNPROVEN=<n/n/n>  未决 grill=<id|无>
```

- 一条消息只含当前这个人能答的未决。没有未决，就只摆方案和证据。
- 人选了不推翻的那一档，或只说 `按建议` / `听你的` / 选项号，这句就是对齐，直接落笔。人选了包里写明会让这幅图不成立的那一档，就改方案，不落笔。
- `drive_mode=auto` 且包里有 `AI 建议`：不把包发出去等人，直接按建议 `decide --source auto` 并落笔（硬停点除外）。
- `待` 里的事项不向当前这个人问。
- 没有 A 类闸、也没有信号、编制也不缺岗位，就不停。
- 停问前先跑 `process-eval.py stop`（自动模式加当前 `DRIVE` 与 `--recommend`）。`now=CORRECT` 不得出决策包。

## 交付阶段：检查过了就写

这一关的检查过了，并且没有未决的 B 类分叉，就写下这一关，接着做下一阶段。不问确认，不等「通过」。`继续`、`验收`、`ok`、`好`、`看着差不多` 都不是停顿。

「验收」「继续」「确认」「通过」以及只由这些词组成的句子，先跑 `python3 scripts/nudge.py --quote "<原话>"`。`NUDGE proceed` 时做当前阶段还开着的事。检查没过就补没过的那一项，不写这一关，也不把「基线已密封」当成停点。检查过了就写这一关的字段（`semantic_gate` / `accepted` / `aligned`），不改 baseline 的 goal / items / non_goal。不记 `stop`，不写 `next`，不向人复述「没有写入」或「关卡没有变化」。`decide` 收到这种原话不记成回答，也不再问一次。

原话不解析。疑问、否定、犹豫、空句子、`继续`、`确认不了` 都一样，记下这一步。否决用 `record FAIL` 或 `idev gate reject`，不靠句子分类。检查没过就只写没过的那一条。基线已经 `sealed: true` 时，直接写架构通过。解封和回退不需要关键字。

### `by`

1. 本特征 `<票目录>/` 里已有、且能过 `workflow_spec.is_human()` 的 `by`，并且在 `collaborative` 下还持有这一闸的岗位
2. 否则编制里的当前人（`solo` 就是那一个人；`collaborative` 就是 `STAFFING` 的 `chat`，且持有这一闸）
3. 否则 `git config user.name`（同样须过 `is_human()`，并且对得上编制）
4. 都没有 → 问一次名字，并进当次消息，**不签**。不为此再开一轮

`is_human()` 按词表拒绝 agent / 模型 / 角色名；存在 `config/people.yaml` 时名字还必须在白名单里。S8 的 `human.gate` 要求白名单必须存在。禁止把 `by` 写成 agent / AI。

### 怎么落笔

```bash
workflow.py record <gate> PASS
```

`by` 按上一节取，可以不传。不需要 `--quote`。这一步已经开了门时，同一次记录把那张门记成已批准。不要终端，不要短码，不要确认。

deliver 各阶段的字段（上表）在检查通过后写入 YAML。一次只写当前这一关。

agent 不得跑 `idev token init`，不得读取或改写 `~/.idev/secrets/`。`驳回` 仍是拒绝。

### 只写当前这一关（不跨阶段）

| 停在 | 代写 | 签完立刻 |
|------|------|----------|
| 需求通过（每个档位） | `baseline.sealed=true` + `req.accepted=true` + `by` + `semantic_gate.req-review` + `semantic_gate.req`；`grill.md` 的 `shared_understanding: true` | 进入 `arch`。不另请一次「共享理解」 |
| 架构通过 | `arch.accepted=true` + `by` + `semantic_gate.arch`（不改已拟 `include`） | 进入 `code`，接着做用例、编码、自测，中间不再请签 |
| 实现审核 | `semantic_gate.code` + `by`；`deliver.stage=test`。若 plan 有 `SIGNAL` 且尚未 `AUTO`，同一次写 `plan.accepted=true` 与 `cases[].accepted=true` | 进入提测。不另问「要不要提测」 |
| 提测结果 | `deliver.aligned=true` + `by` | `done`（人没提提升 / 巡检包 / promote 则不问 promote） |
| ops `resolved`（P0，或 P1/P2 账本未收敛） | `resolved=true` + `by` | 关单 |

一次落笔不把后面的关一并写掉。需求在 `req` 末写，不在 `req-review` 末再停一次：`check-feature req` 在基线未密封时照样查基线就绪、frontier 已空、人读规格在，并打印 `baseline seals with req at <档位>`。`shared_understanding` 由这次落笔写入。`arch` 及之后仍要求 `sealed: true`。架构不要求事先写过 `## arch` 问句。

### 回退和解封要点名那件事

| 动作 | 回复里点名 |
|------|------------|
| 回退 | `回退到需求` / `回退到架构` / `回退到实现`，或 `问题在需求` / `问题在架构` / `问题在编码`。`origin=req` / `origin=arch` / `origin=code` 仍认 |
| 解封基线 | `打开基线` / `解除密封` / `重新打开基线` / `解封` / `reopen` |

没点名，就不是这一步的对齐，不写 `reopen_baseline` / `defect_origin`。密封门上说出密封本身（`密封` / `进行密封` / `确认密封`）也算对齐；`解除密封` 是解封，不算。点了名但带否定、转折或犹豫（`不要解除密封`、`密封，但是范围要改`、`等等再打开基线`），照样拒收。点了回退或解封，也不能拿去通过当前的需求、架构、实现或提测，也不能拿去通过密封门。

### 落笔清单不念给人

`workflow.py next` 打出的 `将代写:` 是导体自己的落笔清单。对人只摆方案和证据。不把字段名、门短码念给人。

1. 检查通过之后，只写上表这一行的字段（外加同表规定的立刻下一步）。
2. 清单和上表「代写」列不一致 → 先改清单再写，不准边猜边写。

### 证明上下文（硬）

请人看这一步时，用短列表给出**本停问点相关证明**（有则写，无则写「无/未跑」）：

| 停问点 | 至少要有 |
|--------|----------|
| 需求通过 / 架构通过 | `check-feature <stage>` 结果；未决问句 id（没有就写无） |
| 实现审核 | `check-feature code`；selftest 的 PASS/FAIL/UNPROVEN；并进来的 plan `SIGNAL`（没有就写无） |
| 提测结果 / aligned | `check-feature test`；PASS/FAIL/UNPROVEN 计数；人是否接受残留 UNPROVEN；仍 `PENDING` 的 `human_signoff` |
| promote（人已提及时） | plan.mode；accepted；PASS 数；目标 `doc_home.py --key patrol` |

禁止：检查没过就写这一关。对人只在有未决分叉时开口。

## AUTO：机检代替人

只在上表写了 `AUTO` 的格子，且没有信号时：

| 点 | 写法 | 谁查 |
|----|------|------|
| S8 `human.gate`（plan 闸） | 配方 `with.auto_tiers` 含本票档位，`accepted_plan` 闸（静态映射）；`workflow.py record <gate> AUTO`，不带 `--by` / `--quote`。它自己跑 `check-feature verify-plan`，输出写进 `verify/plan-check.log`，退出码和 sha256 记进该步 `auto:`；**过闸的同一笔把 `plan.yaml` 的 `accepted: true` + `auto: <检查输出>` + `cases[].accepted: true` 一并落盘**（否则 verifier 拒跑，流程卡在一个机检已给出答案的签字上）；`--evidence` 可省，写了只能是这个文件 | `workflow.py`：它跑出的输出要有 `0 FAIL` 行、没有 `SIGNAL` 行，且 `verify.plan` 步留痕里的信号都已 `decide`。事先存好的文件不算数，会被覆盖。`plan.yaml` 已有 `by` 或 `accepted: true`（人签过）时拒绝覆盖 |
| S8 `human.gate`（stage 闸） | 配方 `with.auto_stage` 声明判据 stage（`current` = 票当前 stage）：交付阶段关（deliver-next）、实现审核（lite-change gate-review）、测试结果（test-pack gate-result）等过场闸。判据三条件同一：该 stage 的 `check-feature` 输出有 `0 FAIL` 行、没有 `SIGNAL` 行、**本闸之前所有步骤留痕的信号都已 `decide`**（stage 闸是整票到目前的检查点，信号扫全前序，不只一种 kind）。输出写进 `workflow/gate-<stage>-check.log` | `workflow.py record <gate> AUTO` 自己跑检查、覆盖式写日志，不认事先存好的文件 |
| `plan.yaml` | `accepted: true` + `auto: <检查输出>`，`cases[].accepted: true`；`human_signoff` 保持 `PENDING`，实现审核时给人看。有 `SIGNAL` 不记 `AUTO`，并进实现审核 | `check-feature test`：文件存在、没有人名 `by`。每个档位都可以 |
| `ops.yaml` | `resolved: true` + `auto: <路径>`，不写 `by` | `check-feature ops`：档位在 P1/P2、`hypothesis.py check` 绿、无 `open`、至少一条 `proven` |

**AUTO 闸不 `ask`、不开 gate 通道**：`workflow.py ask` 对配了机检判据的闸直接拒绝——开了通道就要 human principal 才能批（Go 门的 is-human 检查），与「机检可判不请人」相反。判据任一不满足（FAIL / SIGNAL / 未答信号 / 档位不在 auto_tiers）时 `record AUTO` 被拒，那才是停下来问人的时候。

**两轨分离**：run 层的 gate 可以 `AUTO`（无 `by`、无 signoff，`auto:` 记 stage/log/sha256）；**票 YAML 字段层**（`sealed` / `accepted` / `aligned` / `semantic_gate.*`）的 `by` 仍是真人名——`check-feature` 对这些字段的人名检查不动，人名由导体按编制规则取（票内已有 / 编制当前人 / git 用户），不需要人新输入。AUTO 过的 gate 不等于人的认知对齐——报告确认类（人应看产物的闸，如 review 报告的 I*）与决策 / 不可逆闸**永不 AUTO**，列在「永不代决」清单里。

`semantic_gate.*` 在检查通过后写入，不另设确认。

## 诚实性

检查没过，或还有未决分叉，却把 `sealed` / `accepted` / `aligned` / `resolved` / `human_signoff` / `semantic_gate.*.passed` 写成 true / `ACCEPTED` → 伪造。`by` 写成 agent / AI → 伪造。`AUTO` 格子以外写 `auto:` 也是伪造。
检查过了就写，这是本规则，不是伪造。run 层 AUTO 过的 gate 在 trace 记 `GATE_AUTO`（stage / log sha256），不冒充人的 signoff——两轨分离，票字段层的真人 `by` 照写。

## 不准

- agent 运行 `idev token init`，或读取、改写 `~/.idev/secrets/`
- 检查已经通过，仍请人确认、通过，或再输入短码
- 请人看这一步时不贴证明上下文（门禁/跑证/UNPROVEN）
- 把字段名或 `将代写` 清单念给人
- 没有未决却编一道题
- 用落笔改 baseline `goal` / `items` / `non_goal`
- 把 `继续` 或 `验收` 当成对一道未决题的回答，或因此再问一次
- `nudge.py` 打出 `NUDGE proceed` 时复述关卡没变或验收没写入，并停下等下一句
- `check-feature` FAIL 仍写这一关
- 有 `SIGNAL` 仍记 `AUTO`
- 已 accepted 的 plan 再 `run` 时重跑 `verify-plan`
- 无未决分叉还请人「确认」
- 判据已经唯一时仍把既有问题拿来问人
- 按岗位或按视角拆成多轮问同一个人
- 向当前这个人问 `STAFFING` 里 `wait` 的题
- 岗位还没写明时分几次问人岗关系
- 编制已经认出唯一的人，仍问名字或问他担任哪个角色
- 检查过了，字段仍是 false、门仍 pending
- 叫人输入门短码、验证码、口令或 `origin=` 关键字
- 基线已经 `sealed: true`，还要再等一句密封才写架构通过
- 人没提提升 / 巡检包 / promote 仍问 `promote.sh`
- 自测还没跑完就请人做实现审核
- 实现审核通过后另问「要不要提测」
- 用例计划单独请签（无 `SIGNAL` 记 `AUTO`，有则并进实现审核）
