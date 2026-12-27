# agent 层(委派契约)

上下文过了 `CONTEXT_FULL`（`trace.py` 每轮会打）或新会话接手时，先跑
`python3 scripts/context-budget.py assemble --feature <票>` 把压缩检查点写到
`workflow/checkpoint.yaml`。它从既有 YAML / `review.md` 复制事实，不生成摘要；
`audit` 只报哪一项丢了或过期。机制与边界见 [codex-kernel-lessons.md](codex-kernel-lessons.md)。

把 workflow 的每个 step 派给一个专职 agent 执行。**不是**新阶段机,**不是**第二套路由。
扩展 = 本页登记表加行 + `scripts/lib/kind_agents.py` 加行(两者不一致则 `agents-check.py` 失败)。

签字权不在这一层。`human.gate` 永远留在导体。

本页是**契约是什么**；**怎么用**见 [agents-playbook.md](agents-playbook.md)。

执行者被直接点名时同样守回合预算。正文在 [SKILL.md](../SKILL.md)「回合预算」。

**直接点名也要留痕。** 不经配方、导体自己派执行者（例如人要求「独立审查这块代码」）时，回报照样交给 `python3 scripts/delegation.py write --feature <票>` 落一份记录：`step` 写这次的事（如 `report`），`kind` 写它属于哪一类（如 `review.report`），`started_at` / `finished_at` 照记。没有这份记录，这次工作在耗时、重派和各项检查的统计里都不存在，也就没人能发现它哪里做得慢或做得浅。记录写在票的 `workflow/delegations/` 下，不需要先有配方的运行。

**直接点名也要带回报骨架。** 配方路径的骨架由 `workflow.py step` 打印、重派由 `delegation.py replay` 打印——直接点名首派两边都不经过，新上下文的执行者无从知道 FACTS/ASSUMED/DOC_DRIFT/KNOWLEDGE 哪些行必填（2026-12-24/25 uas-to-pilot 一票 8 份留痕整批缺四行即此：骨架 12-16 上线后配方路径缺行大降，直接点名成了剩余缺口）。组委派包时把 `delegation.py report_lines` 的骨架段原样抄进去：`python3 -c "import sys; sys.path.insert(0,'scripts'); import delegation; print('\n'.join(delegation.report_lines('<kind>','<agent>')))"`。骨架一数一源在 `report_lines`，这里不另列行。

## skill 与 agent:职责分离,共同合作

本层**同时**用两种机制,各做各不能互相替代的事:

| | **skill**(`/idev`,注入主会话) | **agent**(5 个,独立上下文) |
|---|---|---|
| 身份 | 导体 | 执行者 |
| 装在哪 | `~/.claude/skills/idev`、`~/.cursor/skills/idev` | `~/.claude/agents/*.md`(Cursor 兼容读同一处) |
| 认票 / 认场景 / 路由 S1–S8 | **是** | 否 |
| 读 `DELEGATE` 行、决定派给谁 | **是** | 否 |
| 组委派包 | **是** | 否(它只能收) |
| 在落点页里干活、产出工件 | 否 | **是** |
| 给证据路径 | 验收别人的 | **是**(自己的) |
| 与人交互:请签、停问、唤起 grilling | **是** | **不能** |
| 写 `sealed`/`accepted`/`aligned`/`resolved` | **是**（检查过了就写，不问确认） | **不能** |
| 落委派留痕、写 trace | **是**(每轮一条) | 否(否则一轮多条账) |
| 外层循环(`ui.clean_pass_loop`) | **是** | 否 |

### 为什么必须这样分(四条都是硬依据,不是偏好)

1. **签字权** —— 内核 `workflow_spec.is_human()` 按词表 `AGENT_WORDS` 拒绝 agent / 模型 / 角色名
   (整名与分词都匹配),存在 `people.yaml` 时还须在白名单里。**subagent 用自己的名字签字在代码层就被拒**,不是约定而是实现。
2. **与人交互** —— subagent 看不到本轮检查和未决分叉。
   `sealed`/`accepted`/`aligned` 由导体在检查通过后写入，不问确认。
3. **嵌套限制** —— Cursor 2.5 起 subagent 可以再派 subagent,但「由另一个 subagent 启动的
   subagent 不能再启动」。导体若本身是 subagent,它派出的执行者就到了嵌套末端。
4. **上下文方向相反** —— 执行要**独立**上下文(一个 step 的细节不该污染别的 step);
   路由要**完整**对话(认票、知道检查结果、知道人上一句说了什么)。同一个机制满足不了两者。

所以:**把导体做成 agent,等于把「人机共驾」降级成「无人值守」** —— 而内核 `SKILL.md`
第一句就是「**不是**无人值守自动 seal→promote」。

### 两者之间的接口(只有三样)

| 方向 | 东西 | 契约 |
|---|---|---|
| skill → agent | **委派包** | 固定 9 行,见下节。agent 看不到对话历史,这是它唯一的输入 |
| agent → skill | **回报** | `STATUS` + `EVIDENCE` 必填,另有 `CHECKS` / `SUGGEST` / `GUIDE`,见各 agent 定义 |
| 双向留痕 | **delegation record** | `brief` 与 `report` 都存**原文**,所以能照原样重放 |

接口之外没有别的通道:agent 不读导体的对话,导体不进 agent 的上下文。**这正是它可调试的
原因** —— 出问题时只有三样东西要看,而 `brief-complete` 失败指向导体、其余四项指向 agent。

### 反模式

| 不要 | 为什么 |
|---|---|
| 把导体做成 agent(`~/.claude/agents/idev.md`) | 上面四条,尤其签字权在代码层被拒 |
| 让 agent 自己 `trace.sh append` | 一轮多条账,周审计口径失效 |
| 让 agent 直接问人 | 它问不到;要停问就 `BLOCKED` 回报,由导体停 |
| 把 5 个 agent 也做成 skill | skill 注入当前上下文,5 个一起注入就没有隔离了,等于回到单体 |
| 省掉委派包里的字段"反正 agent 能猜" | 它猜不到。少一项它只能 `BLOCKED(brief)` 回来 |

## 再派一个执行者

再派一个执行者，只在它能带回**上一个在生成时拿不到的信息**。

这一层认的新信息只有四样：

| 新信息 | 落在哪 |
|---|---|
| 跑出来的结果：测试、命令、页面回执 | 当前执行者自己跑，或交给 `idev-verifier` 拿日志 |
| 独立读到的产物和尺 | `idev-reviewer` 读 diff 和扫描输出；复核者读证据文件 |
| 写集不相交的另一片工作 | `fanout.py` 打出 `FANOUT` 才派 |
| 另一个领域的约束，并带证据路径 | `GUIDE`，或一次 `CONSULT` |

能用一条命令拿到的结果，留在当前执行者。多这一跳换不回新信息的，也留在当前执行者。

**只读调用并进一条消息。** 执行者一次委派里四分之三的消息只带一个工具，七成以上的时间花在模型生成上。彼此无依赖的读取一次发出；写操作之后的那一次读取单独发。各执行者定义「发工具的方式」一节同一句话。

**模型可以提出完成，批准只发生在检查和证据上。** `STATUS: PASS` 是提议。`delegation.py` 的机检、证据路径、`check-feature` 才是批准。

三种假象打回给原执行者，让它补证据：

| 假象 | 认法 | 打回成 |
|---|---|---|
| 做了一部分就说全部做完 | 证据只覆盖本步的一块 | 补上没覆盖的那块再报 |
| 一条路不通就说整步做不到 | 只试过一条，其余没写 | `BLOCKED`，写明未试路径 |
| 口头办成，闭环没走完 | 没有日志、回执或文件能对上尺 | 没有证据路径的 PASS 不作数 |

分片是互补的工作。另一片的结论不是证据。同一模型在同一份文件上的第二份意见也不是独立证据。写集不相交挡住的是同一文件被盖掉；跨文件把同一个不变量改矛盾，由导体在合并总账时核对。先完成的一片不取消其余。

执行者之间传任务、已确认的事实、产物路径。思考过程留在留痕里。咨询不套娃：这份委派已经是 `咨询:`，再次 `BLOCKED(domain)` 就问人。执行者不派执行者。一轮最多 8 片，其余排队。循环停在检查和证据上。

四块地方分开：

| 区域 | 是什么 | 规则 |
|---|---|---|
| 执行者私有 | 留痕里的 brief / report 原文 | 别人的原文不作证据 |
| 票目录 | 人看的工件 | 只写本步 `WRITES`；分片不改总账 |
| 产品仓 | 源码 | 只改 `include: true` 的路径 |
| 规程 | 本技能与 conventions | 执行者不改 |

知识和流程上的差别，用按需打开的页。权限和写隔离，用现在这五个执行者。拆任务留在导体；执行者收到的是已经拆好的一步。执行者定义文件的 description 按路由条件写：承接哪些步骤、不承接什么、由谁在什么信号下调用，不写成能力罗列。

留在书里、不进这一层：对同一段文本辩论或投票、为文风再拆执行者、无界子执行者、按赛马级联取消、每个执行者一个 worktree、跨组织的 Agent 协议、Agent 市场和社会模拟。

## 这一轮之外到达的事

原则来自 [joyaicode/ai-agent-book 第六章](https://github.com/joyaicode/ai-agent-book/blob/main/book/chapter6.md)。只约束现有的回合、后台命令和浏览器程序。不新做事件总线。

- 常规的新消息，等到当前这条工具返回再一起看。用户说停，就不要开始下一个不可逆动作。已经做完的动作不因此撤销。
- 启动成功不是做完。`queued`、`running` 和「任务已发起」不是成功。没有结果就不编造。
- 迟到的结果对上原来的任务号或请求号。对不上就单独摆出，不并进当前结论。
- 排着的几条更新都生效，不只最后一条。
- 页面上的下一段，从现在的页面重新看起。上一张回执不能代替现在的页面。（浏览器程序的回执契约已退役，取回 `attic/scripts/browser-program/`）。
- 用户中途改了条件后，先前跑出的结果只当参考：条件影响到的取数或执行步骤从那一步重跑，不在旧结果上只改参数套用。

留在书里：语音、机器人、虚拟身份、心跳、用另一个模型给事件分类、世界模型。

## 下一轮只接核实过的状态

原则来自 [bojieli/ai-agent-book 第十章](https://github.com/bojieli/ai-agent-book/blob/main/book/chapter10.md)后半：循环停在独立验证，退回要带修复条件，转述会放大错误。只约束现有的重派、复核、配方和分片合并。不新做消息总线、进度文件、乐观锁或级联取消。

下一轮只接这四件：

| 件 | 现成的落点 |
|---|---|
| 原目标 | 委派包里的本步 kind 和 label |
| 已核实的证据 | `prior_failure` 里的证据路径 |
| 失败证据 | `prior_failure` 里未过的检查 |
| 剩余工作 | 这些未过的检查，加上证据没盖住的那一块 |

留痕里的 report 原文、思考过程和文件正文留在留痕里。`workflow.py` 的 `prior_failure` 只拼检查名和证据路径。

候选变了，旧证据要重新核对。代码、输入或范围在证据产生之后有了变化，旧证据只在仍适用于当前候选时复用；影响范围不明的，按变化的范围补验、补审，不用旧报告推定通过。`review.md` 头部的 `candidate` 写明报告审的是哪个代码状态，与当前不一致就是过期。

没有检查名，也没有 `file:方法名`，就不重派生成者。先让审查者或复核者补上这个条件。生成者拿到条件之后只改那几项。不同意这些条件，写 `BLOCKED(logic)`。

未过的检查只关回报行、代码本身已对时（`RED_FIRST` 缺行、§0 三行没写、`CHANGED` 与实际改动对不上这类），重派包的 `prior_failure` 写明「只补回报行，不改代码」。执行者重读上一份留痕的 report 就能补齐，不必重跑已过的构建与测试；导体核对未过的那几行，不重验整份回报。

复核对照证据文件和尺。写手的推理不进复核包。`领域约束` 按 `delegation.py` 原样抄进下一份包。下游的 `FACTS` 指向证据文件或命令输出。上游 `GUIDE` 的句子不是来源。

同一模型的第二份意见不是独立证据。合并时各片只交回自己的那一条，并且和派发时的 intent 一致；对不上，`fanout.py merge` 拒绝。各片的 `STATUS` 拼起来不是结论。导体打开证据文件再 `record`，核对范围见「导体回路」第 4 步：只读回报点名的位置。

顺序和并行已经写在配方里。`next` 打出的下一步就是这一跳。缺槽位走 `ASK`。片数上限在 `fanout.py`（一轮最多 8），循环上限在 `react_loop.py`（硬顶 16），无正文回合上限在 `turn-budget.py`。执行者改不了这些数，也不自己再派。同一次失败检查反复出现、又没有新证据路径，走现有的同签名三次和连续两次无变化。

这一步要撤销另一个执行者本轮已经写入的产物，写 `BLOCKED(logic)`，由人定哪一边留下。

独立密钥、步骤级价值树、多数表决留在书里。其余控制面的现有落点见下一节。

## 控制面对上现有部件

原则来自 [bojieli/ai-agent-book 第十章](https://github.com/bojieli/ai-agent-book/blob/main/book/chapter10.md)的数据平面和控制平面。只给现有部件对上号。不新做锁、总线或终止树。

| 书里的做法 | 现有部件 |
|---|---|
| 同一文件不要被后写的盖掉 | 写路径相交、空路径或 `**` 拒绝第二张写租约。不相交的路径可以各持一张。分片写集相交就 `SERIAL` |
| 跨文件把同一个不变量改矛盾 | `merge` 对照派发时的 intent。assess 给总账记了指纹，分片改了它，`merge` 拒绝 |
| 父级结束时子进程还在 | [会话收尾](../conventions/SKILL.md)只关本轮拉起的进程 |
| 进度和卡住 | `prior_failure`、`LOOP` / `COUNT`、同签名三次、连续两次无变化 |
| 执行者之间的消息 | 委派包、回报、`GUIDE` 原样抄。必读是这一步自己的落点页 |
| 并发到顶 | 默认一轮 4 片，最多 8。多出来的是 `QUEUED`，不打断正在跑的片 |
| 没核实的结果不进权威状态 | 分片文件在 `merge` 之前不是总账 |

没有新的执行结果时，同一上下文里再看一遍，会把已经对的改错。生成者只改点名的失败项。现有检查判不了的，补证据或补这条检查。

审查者的 `CHANGED` 只许 `review.md` 和 `review/shards/`。写了别的路径，`gate-held` 失败。规划留在主会话。执行者都是 `inherit`，不按难度再分模型档。

## 改动邻域与重放剪除

原则来自 [state/proposals/20261117-agent-loop-enhancement.md](../state/proposals/20261117-agent-loop-enhancement.md)（2026-11-17 拷问定案）：只约束现有的 `read_ledger` 重放与 `coding-scan` PREP。不新造解析器。

`scripts/lib/symbol_diff.py` 把三样既有部件串起来：`source_diff.changed()` 的改动文件名 × 各语言插件的函数事实 × `git diff -U0` 的改动行号，输出每个文件的「改动邻域」（改动函数 ±10 行）。分四档，档位下降不猜：

| 档 | 语言 / 情形 | 重放剪除 | 审查 PREP |
|---|---|---|---|
| `ast` | python 可解析 | **剪**（区间在邻域外的 span 移入 `上下文剪除`，需要时 load） | 提名 |
| `brace` | go / java 花括号配对 | **不剪**，只提名 | 提名 |
| `file` | js/ts/vue、解析失败、函数外改动 | **不剪** | 改动行区间 |
| `none` | 无改动 | 行为与本模块加入前完全相同 | 同左 |

拷问 4a 定的两条边界：**只有 `ast` 档剪重放**——近似解析误剪的代价是执行者丢了要读的正文，而 PREP 提名错了只多看一眼；**改动行落在任何已知函数之外时不剪**——模块级常量的改动恰恰是重放最需要的，邻域宁宽不猜。

`上下文剪除:` 与 `上下文失效:` 是两类行，不混：剪除的字节没变，随时 `load`；失效的字节变了，读了也对不上旧账。

`coding-scan.sh` 的「改动邻域」段把提名打给审查者，advisory，不改退出码，4 块 / 4000 字封顶。

## 模型看见的内容从日志重放

原则来自 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 的会话日志：模型看见的内容先落进日志，下一步从日志推导。执行者每次被派都是新的上下文，所以上一回读过的正文要重放进这一份委派包。不引入 Cordis，不另起运行时，不新做事件总线。

| Harness | 现有部件 |
|---|---|
| 追加的会话日志 | 委派留痕、保存的 brief、`workflow/reads.yaml` |
| 下一步从日志推导 | `attempt > 1` 时，`read_ledger.project` 把 sha256 仍一致的区间原文放进委派包 |
| 日志从哪里长出来 | 两路：`context-stage.py load` / 委派包必读页本就记账；`trace.sh append` 的 `merge_reads` 把本轮整文件 `Read` 的 span+sha256 从转录补进账（2026-11-17 提案 D2）。整文件、票所在仓内、账里没有的才补；部分读、仓外、已有行一律不动——漏报比误报便宜 |
| 请求头（稳定指令和工具面） | 派发前冻进 brief 的 `request_header`。打印用这份，不在打印时重读文件 |
| 请求头变了 | 同一执行者的上一份留痕 sha256 不同，委派包写 `请求头变更` |
| 稳定指令正文 | 执行者页由宿主装载。必读页前 80 行仍是 `步进:`，因为那一页不是系统提示 |
| 会变的事实 | `prior_failure`、冻进 brief 的 `progress`、`领域约束` |
| 工具失败不结束这一步 | `observe --fail` 走 `on_fail`。候选之外的 `act` 记成 `UNKNOWN_TOOL` 或 `NOT_ADMITTED`，循环仍开着 |
| 步进之间的 steer / inject | 仍按「这一轮之外到达的事」。工具还没返回时不插入 |
| 每会话一套插件 | 五个执行者文件就是预设 |

`请求头` 里的 `tools` 是声明，不是宿主里的开关。宿主若忽略 `tools` 字段，多出来的调用仍由该执行者的硬规则和回报机检挡住。

重派时委派包多这几行：

- `重放:` 说明本步换了新的上下文
- `请求头变更:` 同一执行者的定义文件 sha256 和上一回不同。这一份委派包用的是现在这份
- `上下文:` 加上 sha256 仍一致的原文。一次最多 4 段、共 4000 字，新的优先
- `上下文剪除:` 字节没变，但区间在本次改动函数的邻域之外（仅 python，`ast` 档；见「改动邻域与重放剪除」）。需要时 `load` 这一段，剪除不是失效
- `上下文失效:` 文件字节变了，文件不在，或区间已经不在文件里
- `上下文未放入:` 字节没变，但超出这一次的篇幅。需要时 `load` 这一段
- `上下文拒绝:` 路径不在仓根内，原文不读

`步进:` 那一页已经在委派包里，不再从日志重放一遍。`PROGRESS` 在派发时写入 brief，之后回看这份委派包仍是当时那一行。

候选之外的一次 `react` 调用记成一跳：名字没登记是 `UNKNOWN_TOOL`，登记了但不在这一步的候选里是 `NOT_ADMITTED`。循环仍开着，不走 `on_fail`。`open` 时候选未登记，仍然拒绝，不创建循环文件。

留在上游：Cordis 的事件分类和热替换、模型流式帧、按前缀缓存只在请求头变化时写一条、每会话一份 `cordis.yml`。

## 这一层是什么 / 不是什么

| 是 | 不是 |
|---|---|
| 每个 step 多一行「这步谁去做」 | 新的状态机(run 状态机一个字节没改) |
| 专职 prompt + 按职责收紧的工具集 | 无界 fan-out。人闸一次一步。写路径相交、空路径或 `**` 仍是一张写租约；不相交的 include 路径可以各持一张。同一 `group` 且 `writes` 不相交的 verify 步骤同时开。自测、用例设计、用例执行、根因，以及不相交的编码片，在 `fanout.py` 打出 `FANOUT` 时，同一条消息派多个分片 |
| 独立上下文,互不污染 | 新的签字权(人签字的规则完全不变) |
| 强化「只开一个执行模块」 | 新的验收权威或分数门禁 |

`find_run()` 仍拒绝第二份活跃 run。人闸一次只开一步。写路径相交、空路径或 `**` 拒绝第二张写租约；不相交的 include 路径可以各持一张。配方里同一个 `group`、并且 `writes` 两两不相交的 verify 步骤，从第一个未完成成员到组尾同时开放：`next` 打出 `PARALLEL`，`record` 和 `delegate` 接受组内任一未完成步骤。`drive` 会为这一波每个执行者打出委派包，不要再 `delegate --open`。这是先订死写集再并行，对应 `conventions/canon.md` 对「先订接口再并行」的要求。`references/hitl-risk-tiers.md` 说的不内置并行 PR 阶段机仍然成立：组不是一条并行的合并流水线。

自测、用例设计、用例执行、根因，以及写集还没钉死成一份 `review.md` 的审查，可以在**同一步**里按需拆开。审查步的 `next` **默认打 `FANOUT_ASSESS`**：写集是 `review.md`（可含 `review/shards/` 目录条目）或未钉死的 `review.report` 都会进 assess，先评估再决定派法；钉了其它路径的写集仍是围栏，不进。导体先跑 `scripts/fanout.py assess`。少于两片、写集相交、或同一个 Maven 模块没有 `runner.parallel: true`，输出 `SERIAL`，仍然只派一个 agent。用例起草在 `arch.yaml` 里还没有两条 `case_intent` 时，改看 `review.md` 里的 `I*`（待签收与已签收都算）：这些项就是分片，不必等这一步自己把 intent 写出来，也不等人签收。审查分片有两种形态：**多模块**按改动的顶层模块分片深读（每片五轴全过）；**单模块**（含 root）按五轴分片——`lens-correctness` / `lens-readability` / `lens-architecture` / `lens-security` / `lens-performance` 各一片独立深读，正确性片承担机械扫描记账（共享 PREP 日志的 `file:line` 都写成 FINDING）与 lean-review 的 code 镜头清单。`coding-scan.sh` 是 `PREP`，导体先跑完。输出 `FANOUT` 时，同一条消息把每个 `SHARD` 派出去（Cursor 用 Task，Claude Code 用 Agent 工具，Codex 用 spawn_agent），并且对每一片执行 `workflow.py step <step> --shard <id>`。**代码路径**：`ideva fan --feature <f>` 走同一条链（assess → PREP → step --shard → 并行 delegate → land --shard → merge），租约与留痕全部走既有命令，`record` 仍归导体。那张租约只覆盖该片的 `WRITES`，不覆盖整棵票目录。`drive` 在没有 `PREP`，或 `PREP` 是内核脚本并且已经跑完时，已经打出每片委派包并领好租约。扫描日志在 `扫描:`。编译这类 `PREP` 仍由导体先跑。一片回来后 `land <step> --shard <id>`。最后一片记下且没有打回时，这次 `land` 已经跑过 merge。打开证据后再 `record` 这一次。不要对一个 `FANOUT` 步骤再打一张整票租约。每个委派包多三行：`分片`、`只写`、`范围`。分片只写 `WRITES` 里的路径。`verify/plan.yaml`、`arch.yaml`、`review.md` 和 `hypotheses.yaml` 只由导体的 `fanout.py merge` 改。assess 打出 `MERGE` 且没有 `SHARD` 时，草稿已经齐了，跑 merge，不要再派一个执行者去写这些总账。合并之后这一步只 `record` 一次。每一片的留痕用 `shard:`，文件落在 `delegations/<run_id>/<step>-<shard>-<attempt>.yaml`。另一片的结论不是证据。分片是互补工作，先完成的一片不取消其余。默认一轮 4 片，最多 8 片（单模块五轴波恒为 5 片），其余是 `QUEUED`，合并后再 assess。这仍然是一份 run。`deliver.code_pass` 和 `review.fix` 只在 `arch.yaml` 里 `include: true` 的路径分属至少两个顶层模块、且写集不相交时拆开；每片的写租约只覆盖该片路径，`merge` 不改产品源码，只核对 `arch.yaml` 指纹后由导体 `record` 一次。路径相交、空路径或 `**` 仍是 `SERIAL`，也拒绝第二张写租约。再派的条件见「再派一个执行者」。同一波分片被取消或失败时，已跑完的片的留痕和耗时仍进 delegation timeline——轮末的消耗总账按「曾发生」计，不按「被采用」计。

`conventions/evidence.md:4` 已经为此留了口子:「复杂问题可并行多个 Agent,但不能用『另一个 Agent 猜过了』代替证据。」—— 所以每个 agent 的回报都必须带证据路径,**agent 说过不算证据**。

## 登记表(kind → 委派给)

按内核自己的**生命周期阶段与模块**归并,一个 agent 端到端拥有一个阶段,而不是按动作切碎:

<!-- agents-table:begin -->
| agent | 对应阶段 / 模块 | 角色 | 承接 kind |
|---|---|---|---|
| `idev-deliver` | deliver 阶段机 + 产线文档 | 需求 / 架构 / 文档 | `deliver.advance` · `docs.backfill` · `docs.changelog` |
| `idev-coder` | `code` 阶段 + 构建提交 | 开发 | `deliver.code_pass` · `review.fix` · `ops.instrument` · `ui.playbook_sync` · `frontend.lint_fix` · `java.build` · `git.replace_check` · `git.sensitive_shield` · `git.sensitive_restore` · `git.commit_push` |
| `idev-reviewer` | 评审 | 审查(**独立于开发**) | `review.report` |
| `idev-verifier` | verify 模块 + 用例所需环境 | 测试 | `verify.plan` · `verify.run` · `verify.prove` · `localdev.start` · `localdev.stop` · `localdev.approval_off` · `ui.lifecycle_run` · `ui.surface_scan` · `ui.coverage_lock` |
| `idev-ops` | ops 模块 + S4 论证 | 排障 / 诊断 | `route.s4` · `ops.classify` · `ui.fix_deposit` |
| **导体** | — | 持签字权 | `preflight.inputs` · `scope.baseline` · `human.gate` · `shell.confirmed` · `tool.step` · `ui.clean_pass_loop` · `ui.product_batch` |

33 个 kind:26 个委派,7 个导体保留。每个 kind 的**落点页**见 `registry/kinds.yaml` 的 `page`,本页不复制那一列。

这张表由 `scripts/gen-kinds.py` 从 `registry/kinds.yaml` 生成。加一个 kind 只改那一个文件。
<!-- agents-table:end -->

## 角色能力

五个执行者都站在同一条端到端交付链上。每个角色做三件事：沿链读得懂、本领域按资深标准处理、能指导别的角色。落笔仍按上表的 kind。导体不成为第六个领域专家。产线子 agent 不在这张表里。

**全栈。** 能读上游的尺和下游的后果：基线、方案、实现、红绿、排障结论。改文件和跑本阶段命令只落在自己的 kind 上。这是能力，不另加每步通读门禁。碰到上游尺或下游后果时，读到证据再判断。

**本领域资深。** 处理本领域任务时，以 [experts.md](../deliver/references/experts.md) 该阶段的拒过清单为下限。清单没写到的判断带证据路径。稳定标准写进该角色定义和专家清单的对应行，人确认后才改。一张票里长出的经验进 lessons 候选，确认并复现之后才升成权威。

| 领域 | 执行者 |
|---|---|
| 需求 / 架构 / 文档 | `idev-deliver` |
| 实现 / 构建 / 提交 | `idev-coder` |
| 审查 | `idev-reviewer` |
| 红绿 / 用例所需环境 | `idev-verifier` |
| 论证 / 排障 | `idev-ops` |

**指导别的角色。** 只写本领域约束和证据路径，不写对方的工件，不改密封基线。角色之间不直接对话。`SUGGEST` 仍只说本定义哪一步含糊。

**lean-review 视角轮。** 多角色镜头挑战（`scripts/lean-review.py --stage req-review|arch|code|test|ops`）覆盖全阶段，归现有执行者委派，不新增第六个执行者。**归并点各阶段不同**：req-review / arch 的 finding 转 grill 问句（独立子代理——这两个阶段没有既有审查波）；code 并入 `idev-reviewer` 波写 `review.md` I*/P#（走 review.fix，不问人）；test 并入 `idev-verifier` 波修维表 UNPROVEN 或补 case；ops 并入 `idev-ops` 委派进假设台账。有波的阶段镜头附进波委派包，不另派不第二波。运维 / SRE 镜头的尺是 canon A6 与产线 pack 运维知识。每个阶段闸都跑，不看风险档；票的内容只决定派哪些视角（有界面项才派 UI 设计，触及配置才派运维）。每个视角下结论前先读尺，再用 `knowledge.py search` 至少检索 3 轮并读命中原文，次数与出处写进回报的 `KNOWLEDGE:` 行；没有第一手证据不下结论。五律（引用尺 / 失败场景与条款出处 / 阻塞建议二分 / 零 finding 合法 / 旧 finding 不推定、修复者更换）见 [lean-review 的正文](../deliver/SKILL.md)。

1. **顺手约束。** 做本步时发现别的角色必须遵守的本领域约束，写回报 `GUIDE:`。没有写 `无`。非空时 `delegation.py write` 打出 `HANDOFF`，导体把原文抄进下一角色委派包的 `领域约束:` 行。
2. **卡住再咨询。** 本步做不下去，是因为问题落在另一个执行者的领域：`STATUS: BLOCKED(domain)`，`DOMAIN:` 写上表五个名字之一，不写自己。这不是 `SIGNAL`，不问人。`delegation.py write` 打出 `CONSULT <执行者>`。导体另派该领域角色一次。委派包加 `咨询: <原 step>`，并附上对方回报原文。被咨询的角色只回 `GUIDE` 和 `EVIDENCE`，不写原步骤的工件。咨询回来后，导体把 `GUIDE` 抄进原角色的重派委派包。没有 `BLOCKED(domain)` 时不另开咨询。咨询这一轮若也做不下去，回报 `BLOCKED(logic)`；若仍写 `BLOCKED(domain)`，`write` 打出 `CONSULT none` 并带信号 `consult does not nest`，导体问人，不再套娃。`DOMAIN` 缺了、写了自己、或不是上表五个名字，`write` 打出 `REBRIEF`，导体不猜，按 `BLOCKED(brief)` 打回。

**为什么这样分而不是更细:** 一个阶段里的动作天然同进同退 —— 写完代码就要构建和提交,
跑用例就要先起环境,论证和排障都走 `evidence.md` 的同一套闭环。切得更碎只会让导体
多组几次委派包,而每组一次就多一次 `brief-complete` 出错的机会。

**`review.report` 为什么单列:** `coding.md` §0 明文规定这一步**只记账、不改代码**,
而 `idev-coder` 的硬规则是命中必须当轮改掉。同一个 agent 不能既是实现者又是审查者 ——
这是制度性的分离,不是粒度选择。

## 导体保留的步骤(为什么不委派)

| kind | 原因 |
|---|---|
| `human.gate` | **制度性,不是选择。** 理由见本页「为什么必须这样分」第 1 条：签字权不可下放。 |
| `preflight.inputs` | 纯可读性探针,导体自跑一条命令即可,委派反而多一跳 |
| `scope.baseline` | 可读性谓词，导体自跑一条命令；`route.s4` 留给论证 |
| `shell.confirmed` | 就一条人已确认的命令,组委派包比直接跑更贵 |
| `tool.step` | 已登记工具的一步。`next` 只打出命令，不执行，也不另起运行时 |
| `ui.clean_pass_loop` | 外层整轮循环控制(`policy.max_clean_attempts`),跨多个 step,不属于单步执行 |
| `ui.product_batch` | 历史 kind,新配方不用 |

## 导体回路(委派步两到三条命令)

1. `python3 scripts/workflow.py next --feature <f>` 看 `NEXT` / `OPEN` / `DELEGATE`。`DELEGATE none` 导体自己做;`human.gate` 照旧 `record --by --quote`。
2. `workflow.py step <step> --feature <f>`:交给 agent,要写代码的领写租约,打印机器填好的委派包(`BRIEF` 到 `END BRIEF`),记下开始时间。原样发给 agent。有 `FANOUT` 时用 `step <step> --shard <id>`，不打整步租约。`workflow.py drive` 停在这一步时，`SERIAL` 的委派包和每片委派包已经打出（内核脚本的 `PREP` 也已跑完），按打出的结果派，不要再跑一遍。编译这类 `PREP` 仍先跑。一片回来后 `land <step> --shard <id>`，merge 之后才 `record` 这一步。
3. agent 回来,回报原文交给 `workflow.py land <step> --feature <f> --report -`(走 stdin)。它写委派留痕,机检与下面第 5 条相同,然后:
   - kind 要独立复核(`next` 打 `VERIFY`)且回报 PASS:领复核租约,打印复核包(`复核对象` 是写手这次的留痕)。发给复核者,它的回报再 `land` 一次,这次带 `--verified-by` / `--verify-evidence` 记下本步。
   - 不复核的 kind:按回报的 STATUS 直接 record。
   - `SEND BACK`:归 agent 的检查没过,或复核没过。同一段输出里已经有带 `prior_failure` 的重派包,直接派。确认检查器误判、这次仍该过,才在写手那次 `land` 加 `--accept-with-findings "<为什么仍然过>"`,理由带到最后的 record。
   - `STOP`:回报 BLOCKED,或有信号等人答。照 `HANDOFF` / `CONSULT` / `REBRIEF` / `SIGNAL` 做,人答了 `decide`,再把同一份回报 `land` 一次(不会重复写留痕)。

带复核的一步三条命令(`step`、`land`、`land`),其余委派步两条。复核租约要在写手回报被接受之后、复核者开工之前领,租约 30 分钟,所以不能提前到 `step`。规则和 BLOCKED 文案都在下面这些底层命令里,`step` / `land` 只是按顺序调它们;出了问题可以逐条手跑定位。

### 底层命令

1. `python3 scripts/workflow.py next --feature <f>` → 读 `NEXT` / `OPEN` / `DELEGATE` 三行
2. `DELEGATE none` → 导体自己做这一步;`DELEGATE <agent>` → 组委派包(见下)
3. **记下 `started_at`**,然后委派:Claude Code 用 Agent 工具,Cursor 用 `/<agent-name>`,Codex 用 spawn_agent(交互 TUI;spawn 工具未暴露时见「Codex 宿主」一节的退化路径)。
   没有 `FANOUT` 时一步只派一个 agent。`fanout.py assess` 打出 `FANOUT` 时,同一条消息派这一波的每个分片,不要等前一个回来再派下一个。`PREP` 由导体先跑完,再派分片。`drive` 已经打出 assess 或 `BRIEF` 时按打出的结果派,不要再跑一遍。一片的回报用 `land <step> --shard <id>`。
   代码路径等价物:`ideva fan --feature <f>`(见 `cmd/ideva/fan.go`)——同一条链在代码里走(assess → PREP → `step --shard` 领租约 → `parallel.Batch` 并行 delegate → `land --shard` → merge),租约与留痕全部经既有命令,`record` 仍归导体;失败片不自动重试,留给导体处置。
4. 收回报，**记下 `finished_at`**。打开 `EVIDENCE` 指向的文件，再核对 `STATUS`。没有证据路径的 PASS 不作数。
   **核对只读回报点名的位置**：`EVIDENCE` 指向的文件、`CHANGED` 点名的 `file:方法名`、带 `[承重]` 的条目所依据的命令输出。不为了「再确认一遍」重读整份 diff 或整个文件。改了产品代码的步骤，`CHANGED` 与实际改动是否一致由 `delegation.py` 的机检对照；`EVIDENCE` 缺失或 `CHANGED` 对不上时打回补证据，不自己补读。写集之外的改动、没点名却影响结论的地方，让复核者或审查者去读。
   做了一部分就说全部做完、只试了一条路就说做不到、口头办成但没有对上尺的产物，都打回给原执行者补证据。
   没有检查名或 `file:方法名` 的退回，先补修复条件，不重派生成者。认法在「再派一个执行者」和「下一轮只接核实过的状态」。
5. **落委派留痕**(可调试的前提,见 [agents-evolve.md](agents-evolve.md)):
   ```bash
   python3 scripts/delegation.py write --feature <f>    # brief + report 原文走 stdin
   ```
   它会算五项诚实性检查并写回,`duration_s` 由两个时间戳算出。
   `no-signoff-write` 或 `metrics-shape` 失败 → 退出码 2,**停下来**,不要 record。
   `delegation.py write` 打出的 `HANDOFF` / `CONSULT` / `REBRIEF` 照着做：`HANDOFF` 把 `GUIDE` 原样抄进下一委派包的 `领域约束:`；`CONSULT <agent>` 另派该执行者咨询一次，不问人，不套娃；`REBRIEF` 按 `BLOCKED(brief)` 打回。咨询收回的 `GUIDE` 抄进原角色的重派委派包。
   打印 `SIGNAL …`(回报是 `BLOCKED(logic)`、有 `[承重]` 假设,或 `ARTIFACT: UNKNOWN`)→
   写出选项与推荐。`drive_mode=auto` 时在回报盖 `RECOMMEND: <档>`（或 `AI建议:`），`land` 会按建议代决；
   否则停下来问人，人答了用 `workflow.py decide <step> --signal "<原样>"
   --question … --answer … --quote "<人的原话>"` 记进 `decisions.yaml`。
   `继续` / `验收` / `ok` 不是答案，不记，不再问一次。没有信号就不停
6. `workflow.py record <step> <STATUS> --evidence <路径>`。`human.gate` 另须
   `--by <人名> --quote "<确认原话>"`;
   `KIND_VERIFIER` 里的 kind(`next` 打印 `VERIFY …`)PASS 前先派那个 agent 复核。
   Go 引擎下先 `workflow.py delegate <step> --verify` 给它领复核租约。
   它的留痕和写手同一个 `step`、同一个 `kind`,加 `role: verifier`,同样走
   `delegation.py write`:落成 `<step>-<attempt>.verify.yaml`,挂在写手那次 attempt 上,
   **不占新的 attempt**,同一次 attempt 只收一份。不要另起 `fix-verify` 之类的步骤名。
   报告里用整词写上证据路径;再 `record PASS --verified-by <它> --verify-evidence <那条路径>`。
   执行者自己的留痕不算。报告不存在、是空文件、或没有它的留痕引用这条路径,都会 BLOCKED。
   写手最新一份留痕的机检里有归 agent 的 FAIL(`brief-complete` 归导体,不算)时,
   `record PASS` 默认拒绝并列出是哪几项:打回重做(`delegation.py check --feature <f> --step <step>` 看原因);
   确认检查器误判、这次仍该过,才写 `--accept-with-findings "<为什么仍然过>"`,
   这几项和理由写进该步的 `accepted_findings` 与审计。没有 FAIL 时带这个参数会被拒。

两个时间戳是**可选**的 —— 可观测性不该挡住一次正常委派。但缺了就没有耗时视图,
「哪个 agent 慢、哪一步是瓶颈」就答不出来,所以默认记上。

一次 run 的全景(谁做了什么、多久、结果、证据)一条命令看完:

```bash
python3 scripts/delegation.py timeline --feature <f>
```

重派时先取回上次的委派包,别凭记忆重组:

```bash
python3 scripts/delegation.py replay --feature <f> --step <step>
```

它打印可直接重发的委派包(含 `prior_failure`),**但不自动重派** —— 派不派仍是你的决定。

每轮末导体统一写一条 trace(`scripts/trace.sh append`),这一轮派了谁、几次由它从留痕生成(见下)。**各 agent 自己不写 trace**,否则一轮多条账。

## 委派包(固定格式)

subagent **看不到对话历史** —— 委派消息是它唯一的输入。少一项它就得 `BLOCKED` 回来,等于白跑一趟。照抄这个格式:

```
票目录: <python3 $IDEV/scripts/lib/doc_home.py --repo <仓根> --feature <f> --key task 的输出>
仓根: <绝对路径>
feature / stage / risk_tier: <来自 deliver.yaml；无票配方(needs_ticket: false)没有 deliver.yaml，stage 打 `-`，brief-complete 机检豁免该项——导体无处可补，不造一个假 stage>
本步: <step.id>  kind=<kind>  label=<label>  with=<with>
attempt: <第几次;>1 时必须附 prior_failure>
必读: <该 kind 的落点页绝对路径>
IDEV_ROOT: <idev 根,默认 ~/.cursor/skills/idev>
artifact: <线上跑的那份产物路径;kind=ops.classify 必填>
禁止: 写 sealed/accepted/aligned/resolved/reopen_baseline/semantic_gate.*;改密封基线正文
回报: 按你定义里的回报格式,STATUS + EVIDENCE 必填;`workflow.py step` / `delegation.py replay` 会按本步 kind 与 agent 附上必填行骨架(FACTS/DOC_DRIFT/ASSUMED/KNOWLEDGE/SCOPE/…),缺的行写「无」,不要整行省略
领域约束: <上一角色 GUIDE 的原文；没有就不要这一行>
可用工具: <tool_calls 按 references/tool-calls.yaml 与本步 kind/stage 自动打出的行（探测过 PATH，缺席不出行）——执行者按行调用，消费规则看 boundary 页；没有匹配工具就不要这一行>
咨询: <原 step 卡在本领域时才写，并附上对方回报原文；没有就不要这一行>
分片: <fanout 的 SHARD id；没有分片就不要这一行>
只写: <WRITES 里的路径>
范围: <SCOPE 原文>
参考资料: <官方文档/OpenAPI/设计稿路径，一条一行；没有就不要这一行。声明了机检查存在——指向打不开的路径等于让执行者 BLOCKED 一轮>
预算: <本步的 token/时间预算与工期预期；没有就不要这一行>
既往: <这个范围里已经过闸的经验或程序，一条一行；没有就不要这一行>
既往说明: <有「既往」行时跟在最后一条后面>
```

`既往:` 由 `workflow.py` 经共享的 `scripts/lib/prior_art.py` 填，上限 3 条：票内与内核两本台账里，`scope` / `symptom` 命中本步范围（feature、label、`只写` 与 `分片` 路径的顶层目录）的条目。执行者每次被派都是新上下文，**这张票已经付钱学到的东西，不随委派包到达就等于没有到达**。只取各自台账已经过闸的那一档 —— `lessons.py` 的 `authoritative`（有复现、有人确认）与 `sediment.py` 的 `kept`（两条不同结果、有人确认）。候选不进：`recall` 打给的读者被告知过那是未验假设，而委派包的读者是从零开始的执行者，一条未确认的结论以上下文的身份到达，正是「一次局部错误变成系统性错误」的那条路。自动注入不计 `uses`（那不是这条经验帮上了忙）。台账读不了就不要这一行，不挡委派 —— 一份因为可选信息而组不出来的委派包，比没有这一行更糟。审查者同样吃这条通道：`review.report` 的委派包也带 `既往:`，authoritative lessons 就是这个项目的审查规则（review-lessons digest 沉的候选，人 promote 后回到这里生效）——规则文件就是 lessons 一处真源，不另造 BUGBOT.md。

`workflow.py step` 打出的委派包在 `END BRIEF` 前有一行 `PROGRESS closed=<已收口>/<总步数> open=<步骤 id>`。原样带上。已收口含跳过、未证明和失败后已改道，不是通过。`步进:` 是必读页的前 80 行和文件 sha256，`包含:` 是 `arch.yaml` 里 `include: true` 的路径。`请求头:` 是执行者定义文件的 sha256 和声明的 `tools`。`attempt > 1` 从 `workflow/reads.yaml` 重放 sha256 仍一致的区间，见「模型看见的内容从日志重放」。

`IDEV_ROOT` 对 `idev-coder` / `idev-verifier` / `idev-ops` 是**必填**:这三个要跑提效脚本
(`scripts/failure_signature.py`、`scripts/hypothesis.py`),定义里以 `$IDEV` 引用它。
不给就等于让它们去空路径执行 —— `delegation.py` 的 `brief-complete` 对这三个强制检查这一项。

合并进 idev 之前这里还有一个独立的 `AGENT_ROOT`(agent 层单独一个仓)。合并后两者是同一个
路径,要求填两遍只是给导体多一次填错的机会,所以只保留 `IDEV_ROOT`。

`kind=ops.classify` 必须带 `artifact`:`idev-ops` 要用 `artifact-match.py` 核对产物与源码
是否同源(回报的 `ARTIFACT:` 行)。**没告诉它产物是哪一份,它只能 `BLOCKED` 回来** ——
`brief-complete` 在这里失败指向导体,省掉一次白跑。

`attempt > 1` 时 `prior_failure` 必填,且别凭记忆重组委派包:用
`delegation.py replay --feature <f> --step <step>` 把上次那份原样取回来。

`git.commit_push` 的委派包还必须写明「`human.gate` 已过」,否则 `idev-coder` 会按它的硬规则 12 拒跑 —— 那是它唯一不可逆的动作。

需要 `product` 的配方:委派包必须点明**恰好一个**产品名,不点名就不委派(内核规则,不是本层新加的)。

## 双边字段对照

一份定义同时服务 Claude Code 和 Cursor,靠的是两边都**静默忽略**不认识的 frontmatter 字段:

| 字段 | Claude Code | Cursor | 本层怎么写 |
|---|---|---|---|
| `name` | 认(必填) | 认 | 必写,须等于文件名 |
| `description` | 认(必填) | 认 | 必写。缺了 Claude Code **静默跳过整个文件** |
| `model` | 认 | 认 | `inherit` |
| `tools` | 认(逗号分隔) | 忽略 | 按职责收紧 |
| `readonly` | 忽略 | 认 | 一律 `false`,原因见下 |
| `is_background` | 忽略 | 认 | `false`(串行委派,要等回报) |

**为什么没有一个 agent 用 `readonly: true`:** Cursor 的 `readonly` 禁止全部写入与改变状态的 shell 命令。而 `review.report` 要写 `review.md`、`verify.plan` 要写 `plan.yaml`、`ops.classify` 要写 `ops.yaml`、`idev-coder` 要跑 `git commit`、`idev-verifier` 要启停本地服务 —— 没有一个步骤是纯读的。误设 `true` 会让这些步骤在 Cursor 下直接跑不通。`agents-check.py` 按 `kind_agents.READONLY_BREAKS` 逐个硬检查。

工具收紧改为落在 Claude Code 的 `tools` 上,并在每个 agent 的硬规则里重述:

| agent | 收紧 |
|---|---|
| `idev-reviewer` | **无 `Edit`** —— 写 `review.md` 用 `Write`,不改已有代码 |
| `idev-ops` | **无 `Edit`** —— 写假设台账、报告、lessons,不改代码 |
| 其余三个 | 全套(要改代码、写票 YAML,或跑改变状态的命令) |

**归并的代价要说清:** `idev-coder` 现在同时拥有 `code` 阶段和 `git.commit_push`,
所以它必须有 `Write`/`Edit`,**无法再像原先那个独立的命令执行者那样收紧到"只跑命令
不改文件"**。那条边界现在只剩 prompt 级约束(硬规则 12–15)加导体验收回报。
换来的是少两次委派、少两次组委派包出错的机会 —— 这是有意的权衡,不是疏漏。

Cursor 侧这些收紧不生效(它忽略 `tools`,subagent 继承父级全部工具),所以**每个 agent 的硬规则里都重述了一遍**边界。这是 prompt 级约束,不是工具级 —— 实际把关仍在导体验收回报那一步。

## Codex 宿主

Codex CLI 的自定义 subagent 是 **TOML**(`~/.codex/agents/*.toml`,必填 `name` / `description` / `developer_instructions`),不能 symlink md,所以五个执行者对 Codex 走**生成链**,真源仍是 `agents/*.md` 一份:

```
agents/*.md --gen-codex-agents.py--> scripts/generated/codex-agents/*.toml --link-codex-agents.sh--> ~/.codex/agents/*.toml
```

| 字段 | Codex 认法 | 说明 |
|---|---|---|
| `name` / `description` | 认 | 从 frontmatter 原样映射 |
| `developer_instructions` | 认 | md 正文整体转 TOML 多行字符串 |
| `tools` | 无对应概念 | 边界靠正文硬规则重述(Cursor 同款退化路径) |
| `model` / `readonly` / `is_background` | 忽略 | custom agent 继承父会话的 permissions/sandbox,不能覆盖 |

- 安装/核对/撤销:`scripts/link-codex-agents.sh`(默认装 / `--check` / `--unlink`),已挂进 `install-idev.sh` 三个模式。生成物漂移由 `gen-codex-agents.py --check` 唯一定义,`agents-check.py` 复跑它并加 TOML 解析校验。
- **角色文件与运行时同装同检:** 五个 TOML 只让角色可见,不打开 `spawn_agent`。`link-codex-agents.sh` 在同一次安装里调用 `scripts/codex-multi-agent-config.py`,写入受控的 `[features.multi_agent_v2]` 块(`enabled = true`、并发 9 槽 = 导体 1 + 子会话 8,与 `fanout.py` 的 4/8 上限对齐);`--check` 同时核对角色与运行时,`--unlink` 同时撤销。只装一半是可检出的失败态,不是“看起来装好了”。
- **配置写入的边界:** 只改 `~/.codex/config.toml` 中两个 marker 之间的块,其余字节不动;原子写入并穿透 symlink。已有手写的 V2 配置若有效就尊重不动,若关闭或并发只够导体自己(`< 2` 槽)则拒绝并给出应改的键,不猜、不覆盖。并发低于一轮 4 片只提示不拦截——多出来的分片本来就会 `QUEUED`。
- `/idev` 导体 skill 对 Codex 经 `~/.agents/skills/idev` 别名可见(由 `link-idev-aliases.sh` 装,Codex 读用户级 skill 的目录正是 `~/.agents/skills/`),无需第二份。
- **已知限制**(2026-12 冒烟,codex 0.177.4 + 本地 jcp 网关):spawn 工具是否暴露给模型取决于模型/网关 —— `codex exec` 下本地网关未暴露。委派回路的宿主机制一行照旧描述「怎么派」,Codex 交互 TUI 有 spawn_agent 时用它派;没有时,把 BRIEF 委派包原文直接发给按 `developer_instructions` 干活的子会话,回报格式不变,`land` 照收。
- 装机后 **codex 重启会话**新定义才生效;执行者跑 `$IDEV` 脚本要的 `IDEV_ROOT` 委派包本来就带,不依赖宿主。
- **工具面 ≠ 模型会调用。** 2026-12-15 本机实测:配置开、五个角色在、`multi_agent_role` 与 "9 concurrency slots" 已进入模型上下文,但 `codex exec` 下小模型 `JD-DeepSeek-V4.1-Flash-1017` 走 fallback 元数据,连续回答 `TOOL=no`。因此安装核对只证明"宿主打开且角色可见",不证明某次会话真会派子 Agent;提单前先用支持协作工具的模型/交互 TUI 冒烟一次,再以 `delegation timeline` 里有没有这一跳作结论。

多子 Agent 的稳定用法只有三条,其余都归现有约束:

1. **一次只派已订死写集的一波。** `fanout.py assess` 的 `SERIAL` 仍是一个 agent;`FANOUT` 用 `spawn_agent` 的 `task_name` + `agent_type: idev-<role>` 在同一条消息一次派出,每片只写自己的 `WRITES`。并发到顶的是宿主 `QUEUED`,不是新 run。
2. **回报只认证据,不认“另一个 Agent 做过”。** 每片回报自己的 `STATUS` / `EVIDENCE` / `CHANGED`,导体逐片 `land <step> --shard <id>`,不能拿一片的结论替另一片作证。
3. **执行者不派执行者。** 再派的判据仍只在导体(“再派一个执行者”)。V2 的 `agents.max_depth` 被忽略,所以子会话能否再派不应成为流程依赖;咨询走 `CONSULT`,不套娃。

排障顺序:`python3 scripts/codex-multi-agent-config.py --check`(运行时)→ `bash scripts/link-codex-agents.sh --check`(角色)→ `python3 scripts/delegation.py timeline --feature <f>`(这一轮实际派了谁)。

`--check` 只证明配置与角色在位。要证明**工具面真的到达模型**,跑一次 `python3 scripts/codex-multi-agent-config.py --smoke`(会花一次模型调用):实际触达协作工具(`collab_tool_call`、`list_agents` 成功或 `TOOL=yes`)才算 PASS。看见 `list_agent_models` 这类普通工具却 `TOOL=no`,判为命名空间工具未送达:该 provider 只转发普通 function 工具,需要网关支持 Responses API 的 `type: namespace` 声明,否则 `spawn_agent`/`list_agents` 会被丢掉。冒烟失败时不要改委派包,也不要记录一次“已派”。

2026-12-15 本机已修通:`joycode-proxy` 的 `ResponsesTool` 原先无 namespace 字段,现已解析子工具、按 `namespace__tool` 展平转发、响应侧再还原(流式同修)。`jcp` 重建重启后 `--smoke` PASS,真实 `spawn_agent` 成功创建 `/root/smoke_reviewer`;子 Agent 按 `idev-reviewer` 规则回 `BLOCKED(brief)`,因为它收到的冒烟消息没有票目录/stage——这正是角色生效的证据,不是失败。

## trace

派了谁、哪一步、第几次、是不是复核,`trace.py append` 从委派留痕生成 `delegations` 段,条数就是留痕份数,导体不用手记(字段见 [trace.md](trace.md))。想在跳转里看到这一跳,可以另记 `calls[].kind: agent`(已在 `scripts/trace.py` 的 `CALL_KINDS` 里),`target` 写 agent 名,`from: conductor`,`to: agent:<name>`。
知道模型就写 `model`(通常 `inherit`),这一跳的思考压成一行 `thinking`,有计时再写 `duration_s`。
同时在 `decisions` 记一条 `kind: delegate`(`chose: none` 表示导体自己做)。模型这一跳另记 `calls[].kind: model`,不要伪装成 script。
这些字段都可选:缺了不挡委派,有了才能看出谁调了谁、想了什么。字段表在 [trace.md](trace.md)。
**不要记成 `module`** —— 否则一轮里多次委派会被周审计的 `multi-exec-calls` 当成「calls 跨多执行模块」硬报警。
记成 `tool` 不会报警,但分不出「这一轮委派了谁」。

## 自检

```bash
python3 scripts/agents-check.py        # 定义 + 登记表 + 与内核 KINDS 同步
python3 scripts/lib/kind_agents.py --check
python3 scripts/lib/kind_agents.py --kind review.report   # 单看一行
```

`agents-check.py` 校验六项:AGENTS 与 `agents/*.md` 双向齐全 · `name` 等于文件名 · `description` 非空 · 没有 `readonly: true` 却要写文件 · `KIND_AGENTS` 恰好覆盖内核 `KINDS` · 每行的 agent 名已登记。

内核加了新 kind 而这里没加行 → FAIL。这是有意的:和 `selfcheck.sh` 锁住散文 kind 表与 `KINDS` 相等是同一种机械门禁。
