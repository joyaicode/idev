# plan.yaml 契约（schema_version 1）

扩展加登记表的行。修正不兼容的语义时 **+1 `schema_version`**，并写 ADR；旧文件按「未知字段忽略、未知 mode/dimension 当 `UNPROVEN`」读，禁止改写已落盘的 `cases[].evidence`。

权威示例：[plan.example.yaml](plan.example.yaml)。

## 顶栏

| 字段 | 约束 |
|------|------|
| `schema_version` | 整数，当前 `1` |
| `feature` | kebab-case，与 `<票目录>/` 同名 |
| `mode` | 见模式表 |
| `accepted` | 人改为 `true`，或本轮确认用语全签，或 P1/P2 机检无 `SIGNAL` 时带 `auto`，才许 `run` 已勾选用例。见 [chat-confirm-signoff.md](../../references/chat-confirm-signoff.md) |
| `auto` | 可选；P1/P2 无人签时指向 `verify-plan` 的检查输出（须有 `0 FAIL`、无 `SIGNAL`）。与人名 `by` 二选一；P0 不许 |
| `goal` / `non_goal` | 无密封基线则人写。有 `baseline.yaml` `sealed` 则**复制基线原文**，缺则拒写 |
| `entry` | `kind`: `diff` \| `phenomenon` \| `patrol-pack` |
| `impact_candidates` | Skill 提名；人 `include: true/false` |
| `cases` | 可执行项；`mode=test` 时维表六族须有 case 或 `unproven_surfaces` / `unproven.md` |
| `unproven_surfaces` | 可选；无 case 的维必须在此或 `<票目录>/unproven.md` 列出 |
| `human_signoff` | 不可执行项 |
| `revisions` | 追加，不覆盖。每次 plan/run/promote 一条 |

`entry` 按 mode：`logic`/`selftest`/`prove` → `diff`；`debug` → `phenomenon`；`test` → 前两者之一；`patrol` → `patrol-pack`（无包拒跑）。

## 模式（加行，不新开 Skill）

| mode | 入口 | 机器必覆盖的维度（缺 = 该维 `UNPROVEN`） |
|------|------|------------------------------------------|
| `logic` | diff | `correctness` + 人勾选的 `compat` |
| `selftest` | diff | `correctness` + `compat`（必须有 case） |
| `debug` | phenomenon | `repro` + `root-cause-toggle` |
| `test` | diff 或 phenomenon | 维度表全列 |
| `patrol` | patrol-pack | 包内原样重放，不提名新影响面 |
| `prove` | diff | `correctness`（合约覆盖）+ `boundary`（SPOT 边界案例）；结果按证明型四标签（conventions/evidence.md）落 `report.md` |

新 mode：补一行 + 入口 + 维度子集。不要复制 SKILL.md。

## 维度（加行）

| id | 无对照物时 |
|----|------------|
| `correctness` | 必须有可执行 case，否则 `UNPROVEN` |
| `compat` | 未确认的影响面不跑，标 `UNPROVEN` |
| `boundary` / `exception` | 无 case → `UNPROVEN` |
| `concurrency` / `performance` | 无场景包或基线 → `UNPROVEN`，禁止写达标 |
| `ui-prototype` | 无原型对照 → `UNPROVEN` |
| `convention` | 无线程安全/性能/语言特性的可执行断言 → 只进 `human_signoff` |
| `repro` / `root-cause-toggle` | 仅 `debug` |

**设计法对照**（铺 case 骨架时的取点方法，出处见 canon §9）：`boundary` 用边界值法——min / max / 空 / 越界各一点；`correctness` 用等价类——每个有效类与无效类各一点，类内不重复取；`exception` 用错误猜测清单——先列这个动作最可能错在哪（超时 / 断连 / 并发写 / 数据缺失），每项一条 case。取不出点说明维度没想清，回 plan 层补 case_intent，不硬凑。

## 运行器（加行；日后 CLI 只认这些 kind）

| kind | v1 怎么跑 |
|------|-----------|
| `maven-surefire` | `mvn test -pl <module> -am -Pex -Dtest=<selector>` |
| `maven-failsafe` | `mvn verify -pl <module> -am -Pex -Dit.test=<selector> -DfailIfNoTests=false` |
| `shell` | 人确认过的一条命令（curl / 对比文件） |
| `go-test` | `go test -json -count=1 <module>/... -run '^<selector>$'`。**同包多条 case 合并成一次 `-run 'A\|B\|C'`，按 `-json` 的逐测试结果回填各 case，不准每条 case 单起一个 go test 进程**（2026-12-19 mr148：6 条 case 6 次起进程，且与全量包测试重复）；首次编译由 `fanout.py` 的 PREP 预热统一付一次 |
| `frontend-http` | 先走当前产品 `.idev/handoff.yaml` 里的取 Cookie Skill，取该 `env`（local\|test\|prod）的会话 Cookie，再 curl/fetch。无会话则停，不准编 token。UI 对照仍要 `baseline_ref`，否则 `UNPROVEN` |
| `pdd-kit` | `pdd-kit tool <backend> check\|report\|trust`（Go→gobra）。runner 的 `command` 写全命令，`selector` 写 `<file>::<函数>`。pdd-kit 缺席时整条 case 降级为 `UNPROVEN(后端缺失)`，不 BLOCKED；「尚未证明」（超时/缺引理/不支持）也落 `UNPROVEN`，不写 `FAIL` |

新 kind（浏览器、压测）必须带 `baseline_ref`，否则该 case 只能 `UNPROVEN`。`frontend-http` 的 `runner.env` 必填。

## `cases[]`

| 字段 | 约束 |
|------|------|
| `id` | 稳定 slug，修正时不要复用旧 id 装新断言 |
| 与 `case_intent` | 有 `arch.yaml` 时，每条 case 的 `slice_id` + `baseline_item_id` + `dimension` 必须对上一条 `case_intent`，每条 intent 也必须有 case。方案评审时一起写，编码阶段只补 `runner` |
| `slice_id` | 端到端交付时必填，对齐 `req.yaml` 的 slices；无 `deliver.yaml` 可空 |
| `baseline_item_id` | 有密封 `baseline.yaml` 时必填；验收尺是基线 item，不是后来发挥的句子 |
| `dimension` | 维度表 |
| `runner` | `{ kind, module?, selector?, command?, env? }`。`parallel: true` 只对 `maven-*`：这些 selector 不共享该模块的 `target/`，`fanout.py` 才把同一模块拆开。缺省不拆。`go-test` 的 `module` 是包路径：同包 case 恒一片（一次 `go test -json` 覆盖），跨包才拆片 |
| `env_requires` | 可选；这条 case 跑绿需要、且只有人能提供的环境前提（真实账号、可见实例 id、导出的 storage state）。列了它，`check-feature` 在 plan 阶段就打 `SIGNAL: PENDING-ENV`，缺项没补前该 case 保持 `UNPROVEN(PENDING-ENV)`，不派执行者去把环境跑一遍才发现前提不成立。单测/mock 能覆盖的不列 |
| `accepted` | 人改 YAML 或确认用语全签；plan 走 `auto` 时随之全部 `true`。`false` 则 `run` 跳过并 `UNPROVEN` |
| `status` | 只许 `PASS` \| `FAIL` \| `UNPROVEN` |
| `evidence` | 日志相对路径，或未跑原因。分片执行的 `PASS`/`FAIL` 写在票内 `verify/evidence/<case-id>/`。单 agent 执行仍可用 `{module}/target/verify/<case-id>/` |

AI 不得把未执行写成 `PASS`。生成测试的 `selector` 落在 `generatedverify` 包。

## `stats`（`mode: test` 时建议填写；写了就查）

| 字段 | 约束 |
|------|------|
| `executed` | 本轮实际执行的 case 数 |
| `passed` / `failed` | 恒等式 `executed = passed + failed`；`UNPROVEN` 不进计数（它走 unproven.md），`executed: 0` 是「什么都没跑」，FAIL |

防的是完成记录冒充（joy-dev build Completion 的防冒充三件之一）：统计数对不上，说明有数是编的。

## 复用已有测试前：case 可信度五查

一条已有测试**被挂进 cases 只证明它存在**，不证明它的结论配得上基线 item。复用前过五查，查不过的结论写进该 case 的 `evidence` 备注（如「替身限制：mock 网关不覆盖重试路径」），或降 `UNPROVEN`：

1. **替身限制了哪些结论**：mock/stub/内存替身把被测物换掉的那部分行为，正是这条 case 证明不到的部分。替身测得再绿，也只证明替身之外的半段。
2. **断言是否覆盖完整结果**：目标行为有没有副作用（写盘、发消息、状态迁移）没进断言？只断言主返回值的用例覆盖一半。
3. **是否被项目命令收集、是否常被 skip**：一条进不了默认测试入口、或 skip 条件在目标环境恰好成立的 case，等于没挂。
4. **是否依赖共享状态**：依赖别的 case 先跑过 / 共享临时目录 / 共享进程的用例，单独红不了，也就单独证明不了什么。
5. **这条断言放过什么**：写出能骗过该断言的最省事行为（全批通过、只动一个字段、只报完成不执行）；写不出反例的断言说明只覆盖了正路径。

修一类行为时双向用例：`cases[]` 须同时含「该出问题的情形」与「本应保持原样的情形」各至少一条；单向铺 case 的 plan 在 report 记 `单向风险`。

**存量行为先钉再改**（出处见 canon §9）：对没有测试覆盖的存量行为动手（debug 模式修 bug、重构护栏前），先给它补一条**特征测试**——断言写「它现在实际做什么」，红绿都算钉住了现状；改变行为的那次提交里，这条 case 翻红才是「行为真的变了」的证据。特征测试不是回归测试：它不判断对错，只锁定现状供对照。

## `human_signoff[]`

| 字段 | 约束 |
|------|------|
| `id` | `req` / `design` / `arch` / 扩展 slug |
| `status` | 只许 `PENDING` \| `ACCEPTED` \| `REJECTED` |
| `by` | 人名；无确认用语不得填 `ACCEPTED` |

不可执行的「架构达标 / 规约度」只能待在这里。

## 修正与兼容

1. 猜想错了：追加 `revisions[]` + 新 `cases[]`，旧 case 留着当失败证据。
2. 登记表加行：旧 plan 不认识的 id → `UNPROVEN`，不要拒读。
3. 删行或改语义：`schema_version + 1` + ADR；提供只读迁移说明，不批量改写历史 report。
4. 抽 CLI：只实现本文件的读写与 runner 表，不另起一套状态机。

## 试运行评估与进化（加行，不新开 Skill）

台账 `~/.cursor/skills/idev/state/ledger.yaml`：`phase` 只许 `trial` \| `ga`。当前默认 `trial`。台账只有入口这一份，模块目录下不设台账。

反馈标签与提案流程见 [evolve.md](evolve.md)。加 tag / 加诚实性检查 = 改 evolve 登记表。  
`feedback.yaml` / `proposals/` 不是 `plan.yaml` 的字段；未知文件类型不要发明，先加登记。

`report.md` 的 `conductor-eval` 只计件数，不是分数，不进 `cases[].status`。
