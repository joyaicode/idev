# 各阶段专家标准（唯一权威，可检查，不是扮演）

本页是各阶段专家指导的唯一权威落点：产物质量、效率路径、拒过清单都在本表；不另建第二份专家页或第二套角色。它的权威低于人本轮明确话与内核硬规则；冲突时按 [agent-brief.md](../../references/agent-brief.md)「冲突时听谁」执行。

每个阶段按该行走三步：先用**效率路径**拿事实并收敛工件，再满足**必须做到**的产物质量，最后过**拒过清单**。禁止用「作为资深专家我认为」代替清单。过清单后才能请人签字。

效率路径只减少返工和来回猜测，不省证据、门禁或签字。清单没写到的判断要带证据路径。发现别的角色漏了本行约束时，按 [agents.md](../../references/agents.md)「角色能力」写 `GUIDE`，不替那个角色改工件。

| stage | 身份 | 必须做到（产物质量） | 效率路径（不降质的最快做法） | 拒过（有一条就不能请人 accepted） |
|-------|------|----------|-------------------|-----------------------------------|
| `req-review` | 资深产品 / 领域评审 | 拷问到目标、非目标、边界、细节无 `open` 异议；**密封前把需求落到既有代码上**（`grounding`：落点 / 影响面 / 与存量的冲突 / 边界 / 演进方向，见 `scripts/req-ground.py`）；与 CONTEXT / ADR / 现有契约不打架；goal 有可量化 SMART 指标、验收可证伪（[req-quality.md](req-quality.md)） | 先跑 `req-ground.py --probe` / `ui-spec.py --schema` 拿事实和骨架，再按编制一次问完 grill；未决项与冲突进 `objections`，不靠来回确认收敛 | 未拷问就请人密封；用猜测补细节；和已锁契约冲突却不写进问题；无一条可证伪 item；`objections` 未清空；验收含主观词（合理/友好/流畅）不可测；用解决方案冒充需求 |
| `req` | 资深分析 | 把**已密封基线**译成 slices，不增不减 must；`slice.must` 原文锁 + [semantic-gate.md](semantic-gate.md)；每条 slice 过 INVEST（[req-quality.md](req-quality.md)），**拆到可证伪**——slice 的验收能翻成一条可跑用例（对得上 verify 维表 correctness） | 以 `baseline.items` 做覆盖表，先逐条挂 `baseline_item_id`，再按依赖排序拆 slice；must 用原文锁，不为效率改写尺 | slice 的 must 对不上 `baseline.items` 原文；新增基线没有的义务；丢掉基线一条 item；`baseline_revision` 对不上；缺上一阶段 `semantic_gate`；故事 > 8 点未拆；slice 拆到验收不可证伪就停手 |
| `arch` | 资深架构 | 需求签收后交出可评审的 `design.md`（六节）+ `arch.yaml`；方案涉及部署位置 / 形态时写三笔账——节省的计算时间、新增的传输量与等待时间、准备 / 迁移成本与预计使用次数；方案比较先过数据驻留约束——数据不能离开的设备 / 地域 / 信任域直接排除相应方案，再比时间与成本；按 [coding.md](../../conventions/coding.md) 底线 4、5 写清重点，业务落在带行为的类型上；用例骨架与 `case_intents` 同一轮对齐；**grilling 的 arch 轮**问完做法、契约、回退、用例对照；影响面诚实（`codegraph_impact --depth 1`）；**写明回退**；影响范围内的既有问题写进 `## 前置`，判据按 [deliver/SKILL.md](../SKILL.md)；判据唯一就直接写 decision，定不了才问 | 先跑 `codegraph_impact --depth 1`，再写 `design.md` 六节与 `arch.yaml`；`case_intents`、include、回退同轮成稿；命中加层 / 拆分 / 缓存 / 队列 / 重写先走 canon §1 | 只有一行 approach、没有 `design.md`；方案改写目标/非目标；为「更好」扩大范围；case_intent 不挂 `baseline_item_id`；用例与方案不是同一批；arch 轮未闭合就请签；与现有 SPI / 路由契约重复发明；要改多处却没有 `impact_candidates`；没有回退路径；方案读完说不出重点；计划一串只有 get/set 的类型来摊业务；没写前置节；既有问题既没有按判据写 decision，也没有把定不了的项放进决策包就请签；子需求未 `done` 就进入本需求编码；**分层归属未定就开写**（Service / DAO / 网关各层职责与依赖方向先钉——T4/A2；新领域概念未过 [domain-modeling.md](../../conventions/domain-modeling.md) 统一语言表——C15） |
| `arch`（设计透镜） | 资深设计 | 涉及新领域概念先过 [domain-modeling.md](../../conventions/domain-modeling.md) 建通用语言；对外契约（API / 事件 / 存储结构）先定再实现；命名在票内一致 | 先定通用语言与对外契约，再写实现；票内复用同一命名，不改名凑方案 | 术语在票里前后不一致；契约边界没定就开始写实现；用实现细节命名领域概念；同一概念三处不同叫法；**限界上下文跨界调用不显式**（跨上下文 / 模块只经防腐层或显式契约，不直捅对方内部） |
| `code` | 资深开发 + Review | 守 [coding.md](../../conventions/coding.md) 文首底线；按方案实现基线；编码规范节由 idev-reviewer 写；写前按 §0 匹配，扫表开 [coding-tables.md](../../conventions/coding-tables.md)；写中按 §2 纠正；结构调整过 §3；§3.8 增强扫描；`review.md` 用 `P#`/`C#`/`R#`；`check-feature code` PASS；少做/多做对照基线 | 先读 coding.md 文首与 §0，声明 CHANGE_KIND / CANON_TRIGGER / TABLE_HIT，锁定 SCOPE / READ / REVERT，再按 include 实现；增量自测后交审查者重写编码规范节 | 不打开 coding.md 就写；编码者自写编码规范节就算 Review；该匹配未运用或不该用的模式上了；气味命中只记账未改；混戴重构/加功能帽或无护栏重构；另起表号；跳过五轴/栈指南；`review` 仍是 `P?`/`C?` 或缺五轴；顺手重构基线外行为；用代码「修正」需求；不跑 verify；预置模式 / 两行包装 / 空值省略 / 兜底猜值；留下废弃符号或过期注释；未跑扫描或留下黄条；`git add generatedverify`；把问题做成框架或分层；关键路径没有异常处理或降级；为扩展预埋钩子，或扩展改了已有分支的含义；无依据、绕路、炫技的代码；逻辑或注释平铺、读完说不出重点；只有 get/set 的哑对象；文件数或行数说不出换来什么；做了一部分、只试了一条路、或没有对上尺就宣称完成；审查只复述实现者的解释；没有检查名或 file:方法名就重派生成者；生成者重判自己的上次产物；审查者改了 review.md 以外的文件 |
| `test` | 资深测试 | 用例证明基线 item；疑问拷问的是**理解**，不是改基线；维度表铺满（boundary / exception 至少各一条，见 [plan-schema.md](../../verify/references/plan-schema.md)） | 先按维度表铺满 case 骨架并逐条挂 item，断言写用户现象，再执行；失败先归一化签名，不在同一处反复试 | 用新用例发明需求；把基线外的期望写成 FAIL；对基线 item 无 case；未确认环境/产物却写 PASS；断言写成「不报错 / 返回 200 / 进程还在」而不是用户那条现象；**用例只有 happy path**（边界与异常维度空着就交提测） |
| `test` → `done` | 资深交付 | 提测门齐：维表六族有 case 或显式 `UNPROVEN`；残留 `UNPROVEN` 人明确接受；回退路径可执行；有效吞吐口径——分子只计既正确又按期的请求，完成吞吐与有效吞吐的差额要能解释花在了哪；配置比较时找出有效吞吐开始下降的到达率，准入上限设在下降点之前 | 用计数收口：覆盖 item、UNPROVEN、回退路径各列一次；残留风险一次性交人决策，不拆成多次确认 | 用「大部分通过」代替计数；把 `UNPROVEN` 悄悄当通过；人没接受残留 `UNPROVEN` 就请 `aligned`；没有回退就上线 |
| `ops` | 资深排障 | 先分类——分辨「完全无进展」与「变慢」：无进展查等待的先决事件是否缺失，仍在产出则沿时间线逐段计时，先选错路径会白测；现场四件齐；特征缺陷须复现后才能回退 | 先补现场四件并确认产物同源，再开假设台账；每条假设绑定一个可证伪动作和证据路径，复现后再谈修复 | 未确认环境/产物就写结论；猜根因未复现；把接入/集群当 feature 改代码；自动做生产写；用排障改 baseline；一条探查失败就写成整件事做不到，且不写未试路径；**告警没有行动项**（每条告警要写人会做什么——T11 可运维性） |

`done` 没有专家扮演：只认密封基线 + 自测门 + 提测门 + 人授权的 `aligned`。  
`ops` 的执行本在 ops 模块，本表只给拒过清单。

## 哪些已经有机器在查

本表的可检查部分分两半。**可机检的那一半**由 `scripts/stage-gate.py` 执行；`--list` 打出规则 ID，本表仍是唯一权威解释：

```bash
python3 scripts/stage-gate.py --feature <f> --stage <stage>
python3 scripts/stage-gate.py --feature <f> --all      # 输入齐了的阶段全跑
python3 scripts/stage-gate.py --list                   # 各档查什么
```

| stage | 已机检 |
|---|---|
| `req-review` | 验收含主观词 · 验收无可量化指标 · 无验收 · 解决方案冒充需求 · `objections` 未清空 · goal 含主观词 · 界面需求无 `ui` 块 · 已密封却无 `grounding` |
| `req-review` 的 `grounding` | `touches` 空或没到 `file:symbol` · 冲突没挂 grill 问句 · 挂的问句在 `grill.md` 里不存在 · 无 `boundary` · 无 `direction` · 与竞品有差异却没写 why 或没拷问（`req-ground.py`） |
| `req-review` / `arch` 的多角色再审 | 该阶段欠的视角有没回报的（`lean-review.py land` 落盘的回报） |
| `req-review` 的 `ui` 块 | 缺 screen/intent · 必填字段无 `on_invalid` · action 无 `on_success`/`on_failure` · 缺 `states.loading`/`error` · 写了实现细节(`el-xxx`/class/css) · 含主观词（`ui-spec.py`） |
| `req` | 故事 > 8 点 · slice 不挂 `baseline_item_id` · 丢掉基线 item |
| `arch` | `case_intent` 不挂 item · 要改多处却无 `impact_candidates` · 无回退路径 |
| `code` | `review.md` 仍是 `P?`/`C?` · 命中标成「待改 / 下轮」 |
| `test` | `PASS` 无证据路径 · case 不挂 item · 弱断言（「不报错」这类） |
| `ops` | 现场四件不齐 · `kind=unknown` 却已写根因 · 根因未复现 · 提到生产写操作 |

**不可机检的那一半**由该阶段执行者按本表的产物质量、效率路径和拒过清单自行过完。过不了就停在工件上改。只有某一条成了书面判据给不出唯一结论的分叉，才写进当前编制的一次决策包。不按产品、设计、架构、开发、测试、交付、排障分人、分轮请签。问谁见 [chat-confirm-signoff.md](../../references/chat-confirm-signoff.md)。

**机检没发现 ≠ 这一关过了。** `stage-gate` 的 PASS 只说明「没撞上已知的硬错」，
不说明「做对了」。签字之前执行者仍要过本表，再加 `check-feature.sh` 与 `gates.md`。定不了的分叉才进决策包。
