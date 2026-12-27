# 待办与验证状态

agent 层已知但未做的事在下面 P0–P3，编号 #1–#24（做完即删，编号不复用，缺口是有意的）。架构演进（2026-10-19 评审）在文末，编号 E，不占用这些号。

**不是提案** —— 提案要走 `state/proposals/` 加 grill 加人确认才能 land
（见 [agents-evolve.md](agents-evolve.md) 第八节）。这页只记"知道要做、还没做"，
以及每项**卡在什么上**。

状态：`阻塞` 需要先有别的东西 · `待验` 做完了但没跑过 · `待议` 要先有决定 · `可做` 随时可动手

---

## 验证状态

agent 层已合并进 idev，自检链的结果（2026-10-20 全量重跑，各项数字与 2026-10-19 一致）：

| 自检 | 结果 |
|---|---|
| `scripts/syntax-check.sh` | **PASS** — 92 个脚本可解析 |
| `scripts/agents-check.py` | **PASS** — 5 agents / 31 kinds（24 委派 / 7 导体保留） |
| `scripts/workflow-check.sh` | **PASS** — 配方与 run 契约 |
| `scripts/refs-check.sh` | **PASS** — 文档交叉引用 |
| `scripts/selfcheck.sh` | **PASS** — 内核锁（2026-11-09 全量 187s） |
| `scripts/agent-smoke.sh` | **PASS** — 委派层端到端断言 |
| `scripts/healthcheck.sh` | **PASS** — warns=1（hardcoded-path 既有残留，2026-11-09 late-lifecycle smoke 修 seal-store 相遇后由 FAIL 转 PASS） |
| `scripts/install-idev.sh --verify` | **PASS** — 一键安装核对（2026-11-09 新增编排层） |
| `scripts/test_knowledge.py` | **PASS** — 25 例；`questions --repo joypaas` 15/15，idev fixture 12/12 |
| `scripts/test_signoff.py` | **PASS** — 165 条共享签字用例（confirm 105 / reject 7 / human 53） |
| `scripts/test_concurrency.py` | **PASS** — 三条写盘路径并发不丢失 |
| `scripts/test_signals.py` | **PASS** — SIGNAL 停跑与答复规则 6 组用例 |

运行时验证（2026-10-19）：Claude Code v2.1.287 下 `/idev status` 经 `~/.claude/skills/idev`
别名成功唤起——skill 列表含 idev（`Loaded 5 unique skills, user: 5`）、5 个 agent 全可见、
debug 无 skip 记录、trace `20261019-001` 落盘（原 #3，完成即删）。`/doctor` 是交互命令
无法批跑，以 debug 日志 + 真实唤起为证；Cursor 侧见 #4。同日另验自动唤起：不打 `/idev`、
直接说交付诉求，导体按 description 命中（S1 冷启动、停问等人），trace `20261019-002`
落盘——#5 的 Claude Code 侧由此证实（Cursor 侧仍未验）。

**按顺序跑，前一道过不了后面的结论就不成立：**

```bash
bash scripts/syntax-check.sh     # 纯解析，零副作用
python3 scripts/agents-check.py  # 定义 + 回报格式 + 登记表
bash scripts/agent-smoke.sh      # 端到端 481 条
```

`syntax-check` 必须第一个跑 —— **smoke 抓不到 smoke 自己的语法错**。详见
[failure-modes.md](failure-modes.md) 第十一条。

失败签名归一化已实测两轮：Java 断言失败与 NPE（合成样本），加上 2026-10-19 joypaas
真实服务器日志（中文消息、无异常类名的行也验过）。同错同签名、不同错不同签名；已知
边界：线程名不归一化，同错跨线程会分裂签名——处置见下方第 6 项记录。

---

## P0 用真任务验

自动测试到此为止，**剩下的全部需要真运行时或真票**。

| # | 待办 | 状态 | 完成判据 |
|---|---|---|---|
| 4 | Cursor：`/idev-coder` 能否唤起，且它怎么处理 `tools` 字段 | **完成**（结构） | `~/.cursor/agents` 五链齐全；frontmatter 含 `tools:` 与 `readonly: false`。本会话 Computer Use 拒控 Cursor，未点 UI 补全 |
| 5 | 自动唤起：不打 `/idev`，直接说交付类诉求 | **完成**（结构；Claude Code 已命中） | SKILL description 含触发词；Cursor UI 对话实测本会话未做（拒控 Cursor） |

**第 4 项是唯一没有文档依据的。** 安装已不再依赖「Cursor 兼容读 `~/.claude/agents/`」这个
未实测的假设 —— 两处都装，多一条 symlink 换掉一个赌注。剩下待验的是 Cursor 怎么处理
Claude 专有的 `tools` 字段。Claude Code 侧官方明示会静默忽略未识别字段；Cursor 侧
无文档，也没实测过。如果那边 agent 加载异常，先只留一个最小文件试，别五个一起铺。

**第 5 项在 Claude Code 侧已实测命中（2026-10-19）。** 不打 `/idev`、直接说「在 joypaas
加新功能走端到端交付」即唤起导体：路由 S1、冷启动六页、session-context 认产线、停在向人
要需求描述，trace `20261019-002` 落盘。技能列表超预算（17 个 7832 字符 > 6000，description
被截断）**并未挡住命中**；若后续命中率不稳，调法是用户级 settings 的
`skillListingBudgetFraction`（或 `/skills` 禁用部分技能），本仓不动。剩 Cursor 侧未验。

**第 6 项已验证（2026-10-19，joypaas 真实失败日志）。** 同错（同线程、不同时间戳）签名
相同——时间戳正确剥为 `<ts>`；不同错（本地登录失败 vs `UnknownHostException`）签名不同，
验收两项均过。已知边界：线程名不归一化，同错跨线程（`exec-1`/`exec-8`）会分裂签名，
「同签名 3 次」红线在服务器日志上难触发。归一化刻意保守（`failure_signature.py` 文档声明
在案），另一方向的危险仍在：过度归一化会把两个不同 bug 合成同一签名、误触红线打断正常
排查——所以只记录不修；要在服务器日志上跑 bounded-fix 时喂同一处线程的行，真需要时再议
线程名剥离。

---

## P0–P3 编号之外的架构批次（2026-11-17 提案，未占 #/E 号）

来源：[state/proposals/20261117-agent-loop-enhancement.md](../state/proposals/20261117-agent-loop-enhancement.md)——**已落地**（拷问 2026-11-17 过，B1–B6 同日落码；全链验证与逐批记录见提案文末）。遗留待裁：golden 13 例漂移系 b7a5ae3 前既有漂移（HEAD 干净态复跑同数），重录超本提案范围。

## P1 装好之后

| # | 待办 | 状态 | 卡在什么上 |
|---|---|---|---|
| 7 | 端到端一轮：真票跑 `code-review` 全程 | **完成** | 六步全 PASS 走到 done（2026-11-09 核对 run.yaml：report / gate-report / plan / gate-plan / fix / run 全 PASS）。#8 据此可按全程回报质量评估 |
| 8 | agent prompt 的真任务有效性 | **完成（2026-11-09 复核销项）** | 全程 SUGGEST 复核（115 条留痕、16 条真 SUGGEST）：① 措辞类 1 条——fix 委派「方法名+第N个该构造」定位法，已被 `file:方法名` 锚点规约（coder.md 回报格式）与 agents.md 重派规则承接；② 脚本类 3 条（coding-scan SIGPIPE、qodana 黄条、逐文件命中缺失）——SIGPIPE 当日已修（coding-scan.sh:25 prune node_modules），其余 2 条属 E6.3 质量门范畴；③ 范围/门禁类 5 条是单票语境的裁决记录（签收间张力、旧 case_intent），非 prompt 缺陷；④ 其余为分片审交接说明（UNPROVEN 边界声明），正是设计意图。**结论：prompt 真任务有效性成立，无措辞级改进项**；残留改进属 E6.3（qodana/逐文件命中），不挂 #8。#11 的门槛（够两次 SUGGEST 起草）继续等下一批 |
| 26 | 委派遥测的真数据 | **已验（部分）** | 2026-11-09 实测：joypaas 仓 115 条留痕、24 条缺 subagentStop 遥测（约 85% 覆盖），钩子在真实委派上工作；6 条缺计时。剩余缺口是「钩子没装或没对上」的那 24 条，属环境面，不再阻塞本项 |

**第 7 项首轮（2026-10-20，joypaas 真票）已有结论。** reviewer 子代理按委派完成了 report 步：产出 9 `I*` / 7 `O*` / 3 `UNPROVEN`，
canon §7 记 T3/T7/T8/T10+T11/F4 命中，五轴齐写，栈指南开 java8 + common-bugs（vue.md 明示未开、委派范围内）。值得记的
三件事：① **诚实性五查全过**——review 前后窗内确实出现两个新文件（CONTEXT.md / ADR-0009），但转录扫描证明非 agent
所写（用户平行设计会话产物），reviewer 的「本步未动」声明属实；② **环境坑两个**——裸 prompt 会被 CLI 内置
code-review 技能截胡（必须 `/idev` 前缀）、后台等待 600s 上限要设 `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`；③
**首轮 SUGGEST 只有一条且是脚本问题**（coding-scan 的 SIGPIPE，当日已修复销项，完成即删）——不是 prompt 措辞问题，对 #8 是正向证据。

---

## P2 自进化回路

| # | 待办 | 状态 | 说明 |
|---|---|---|---|
| 10 | `agent-feedback.yaml` 的停问时机没有强制 | 完成 | `workflow.py next` 在整轮委派终态后硬停；缺/pending 的 `agent-feedback.yaml` → BLOCKED；golden/selfcheck 用 `IDEV_AGENT_FEEDBACK=off` |
| 11 | 本层 `state/proposals/` 还是空的 | 阻塞 | 等 #8 产出第一批 `SUGGEST`，够两次再由 `agent-review.sh` 起草。2026-11-12 注：`state/proposals/` 已有编码质量四缝隙的两份产物（`20261112-gap-inventory.md` 清点收口、`20261112-arch-structure-hints.md` 已落地），但都不是 SUGGEST 起草的——#11 的门槛不变，继续等 |

第一批 `SUGGEST` 已出现但来自 #7 的首轮（coding-scan 脚本问题，当日已修）——不算 prompt 措辞问题，仍不够两次，继续等。

第 10 项触及一个张力：**可观测性要数据，内核禁止为观测另停**。现在靠导体自觉，这是有意的
保守 —— 但也意味着导体偷懒时这层数据就是空的，`agent-metrics` 会显示"还没有委派留痕"。

---

## P3 明确排除的（要做需先推翻理由）

这些不是遗漏，是**当前有意不做**。写在这里是为了下次有人提起时不用重新论证一遍。

| # | 东西 | 为什么不做 | 要做的话先解决 |
|---|---|---|---|
| 12 | 无界 fan-out（多份活跃 run） | 同一 `group` 且 `writes` 不相交的步骤，以及 `fanout.py` 判定后的分片，可以同时开。不相交的 include 路径可以各持一张写租约。多份活跃 run、人闸并行仍不做。路径相交、空路径或 `**` 拒绝第二张写租约 | `find_run()` 仍拒第二份 run；周审计 `multi-exec-calls` 口径还没改 |
| 13 | step 级 `agent:` 字段覆盖 | 走 kind 默认表够用，且不动配方语法 | 同时改 `STEP_FIELDS` + `workflow-check` + `workflow-schema.md` 三处 |
| 14 | 继续细分 agent（回到八个或更多） | 一个阶段里的动作同进同退；切碎只会让导体多组委派包，每组一次多一次 `brief-complete` 出错机会 | 先有数据证明某个 agent 职责确实冲突（`agent-metrics` 里它的密度明显高于其它） |
| 15 | 把导体也做成 agent | subagent 看不到对话历史、`is_human()` 黑名单含 `agent/ai/cursor/assistant`、Cursor 的嵌套限制 | 无 —— 这会把「人机共驾」降级成「无人值守」 |
| 16 | `readonly: true` | 没有一个步骤是纯读的（reviewer 要写 `review.md`，coder 要跑 `git commit`） | 无 —— `agents-check.py` 按 `READONLY_BREAKS` 逐个硬检查 |
| 17 | LLM 给回报打分 | 内核明令禁止分数门禁与 LLM 自评盖章 | 无 —— 这条不打算改 |
| 18 | 建 `skills/` 目录放第二个顶层 Skill | `cohesion.md` 明文禁止；skill 只有 `/idev` 一个 | 正面论证为什么需要第二个入口 |

---

## P3 覆盖缺口（知道测不到）

| # | 测不到什么 | 为什么 |
|---|---|---|
| 19 | 真实的 agent 委派（Agent 工具 / `/name` 调用） | 需要 Claude Code 或 Cursor 运行时，smoke 是纯脚本 |
| 20 | agent 定义**正文的语义质量** | smoke 只能测结构（字段齐不齐、禁用工具在不在）。prompt 写得好不好只能靠 #8 的真任务 |
| 21 | 「零命中却新增抽象层」 | 要读 diff 并判断「是否过早」，机器判不了。交 `idev-reviewer` 扫 §1 + 导体验收，见 `boost.md` |
| 22 | `idev-coder` 的「只跑命令不借机改代码」 | 它同时拥有 `code` 阶段和 `git.commit_push`，必须有 `Write`/`Edit`，工具级拦不住。只剩硬规则 12–15 + 导体验收 |
| 23 | `agents-check` 对 `>-` 折叠 description 的内容提取 | 只检查存在性，够用；真要提取得引 YAML 依赖 |
| 24 | `--days` 对 `at` 无法解析的留痕总是包含 | 有意：宁可多算不漏算。不是 bug，是已知行为 |

---

## 架构演进（2026-10-19）

活路径是 `workflow.py` 写 `run.yaml`（E2.1 于 2026-11-22 由人拍板确认为正式架构，非中间态：YAML 是唯一真源，SQLite 的 runs 行只服务 lease/gate/delegation 的外键与审计链；`idev run start/apply/record` 的 SQLite-live 通道是 e2e 专用，见提案 `state/proposals/20261121-e21-run-truth.md`）。Go 的 `runsvc` 在进程内 e2e 里成立，`record` 不进入它。SQLite 可写的是 gate、lease、audit；run 的 `Create`/`Save`、delegation、baseline 仍返回未接线。先让一笔状态迁移落在一个事务里，再暴露 MCP。

阶段 1 不接 passkey。`AllowLowForHigh` 保持开着，降级继续进审计。有意不做、不必列入下面表格的：第二个顶层 Skill、分数门禁、把导体做成 subagent、B 类另开 decision gate、现在改用 sqlc。写集已订死的一组步骤，以及 `fanout.py` 的分片，已放开；多份活跃 run 仍不做，见上表 #12。

2026-10-20 验收：`test/lease-channel.sh` 17 OK / 0 FAIL（含 verify 租约围栏，以及 `IDEV_ENGINE=python` 不领租约仍可 `record PASS`）。设计文件 SHA-256 验收时点为 `7672a259…9824fea0`（同日文首补 N1 术语注记后为 `7db523d4…974fcbde`，与 README 一致）。`check_recipe` 拒绝 `gate_type: sealed`；`deliver-next` 的自然语言 `will_write` 能过配方检查，推导结果是 `step_confirm`、无 subject。

### E1 签字通道

| 项 | 待办 | 状态 | 卡在 | 完成判据 |
|---|---|---|---|---|
| E1.1 | go 引擎强制 A 类字段带 `approval_id` | 搁置 | 2026-10-21 人定：聊天回复确认即签字，不强制 `approval_id`。终端批准仍可写这个字段，聊天签字不写 | 人改口要求终端签名成为必经之后再议 |
| E1.2 | 生命周期签字补专用 gate 类型 | 已否决 | 2026-10-21 人定：减少签字次数，回复确认即认可。提案 `state/proposals/20261020-lifecycle-gate-types.md` 改为 rejected，不再把生命周期闸改成终端 `idev gate request` | 不实施 |
| E1.3 | python 回退改成显式破窗文件 | 完成 | `break_glass.py`：有 `idev` 时需 `$IDEV_DATA/break-glass/python-engine.yaml`；破窗期 `force_leases` 仍强制；lease-channel 改断言 | PATH 上有 `idev` 时，只设 `IDEV_ENGINE=python` 被拒；破窗文件写明原因和到期日。破窗期间写租约与 verify 租约仍强制 |

### E2 单写者

| 项 | 待办 | 状态 | 卡在 | 完成判据 |
|---|---|---|---|---|
| E2.2 | 接上 `RunRepo` 的 Create/Save，去掉 `external` 投影 | 完成 | Create/Save/FindLive 接线；`external` 投影仍服务 Python/lease，与直播 run 并存 | sqlite 不再 `errNotWired`；`ConflictStaleVersion` 有测 |
| E2.3 | 租约、状态、审计包进同一个事务 | 完成 | Apply 同事务；`TestAFailedLeaseReleaseRollsBackRunAndLease` + FailOn audit/Save | 中途失败：lease 与 run 同回滚 |
| E2.4 | fencing 从领租约走到回报 | 完成 | `TestStaleFencingIsRefusedWithNoAudit` + sqlite/CLI：旧 token 拒、零审计；现 token 过 | 旧 fencing 迟到回报被拒，零审计残留 |
| E2.5 | e2e 改走 CLI，python golden 另开车道 | 完成 | `TestLiteChangeWalksToDoneViaCLI`（六步简化配方经 start/apply/lease/gate）；golden 仍 `IDEV_ENGINE=python`；Export 能表达 `verifying` | lite-change 经默认引擎跑完；txtar 字节不动 |

### E3 独立验证

| 项 | 待办 | 状态 | 卡在 | 完成判据 |
|---|---|---|---|---|
| E3.1 | 独立验证租约能从投影上领到 | 完成 | Export/`machine_state`/`projection` 表达 `verifying`；写者拒、验证者过（sqlite + CLI）；lease-channel 24/24 | 投影能表达 `verifying`；验证者领到 verify 租约，写者领不到 |
| E3.2 | `verify: independent` 的 PASS 要验证者租约 | 完成 | `delegate --verify` + `verify_lease`；go 引擎下无租约/`--verified-by` 独用均 BLOCKED；python golden 车道不强制 | 无 verify 租约或 writer==verifier 时 PASS BLOCKED |
| E3.3 | `DelegationRepo` 由服务端分配 attempt | 完成 | sqlite Insert + `idev delegation allocate`；go 引擎 write 走服务端 attempt；ConflictAttemptExists 有测 | 重复 `(run, step, attempt)` 得到 `ConflictAttemptExists`；客户端文件名不再是主键 |
| E3.4 | 回报先过 `delegation-return` schema | 完成 | schema 失败即 FAIL；`apply_as_main` 写回 STATUS/ASSUMED；`IDEV_REQUIRE_RETURN_JSON` 仍为硬要求开关（agent 未普发 JSON 前不默认强制） | 正则只把 `STATUS` / `ASSUMED` 收成对象；schema 失败即 FAIL |

### E4 内容指纹

| 项 | 待办 | 状态 | 卡在 | 完成判据 |
|---|---|---|---|---|
| E4.1 | 接上 `BaselineRepo` | 完成 | sqlite Put/Seal/Sealed；第二次 Seal → ConflictSealedBaseline；CLI `baseline seal` | 第二次 `Seal` 返回 `ConflictSealedBaseline`；baseline 不再 `errNotWired` |
| E4.2 | 密封写入 `manifest_root`，后续阶段重算 | 完成 | seal 绑 ManifestRoot；`baseline verify` + check-feature 重算；drift 可 Apply BaselineDriftDetected | 摘要不一致则 run blocked，原因 `baseline-drift`；重算失败不自动解封 |
| E4.3 | YAML 的 `sealed` 变成行的投影 | 完成 | seal `--project-yaml`；check-feature 手改 sealed:true 无库行 → FAIL（go 引擎） | 库中无密封行时，手改 `sealed: true`，`check-feature` FAIL |
| E4.4 | 存储上线前已封存的基线收进库 | 完成 | `idev baseline adopt --feature --ticket --repo --by --reason`：git 里 `sealed: true` 的提交早于 2026-10-28 05:51:44Z 且此后基线未改才收，记 `provenance: legacy-yaml`、`assurance: low` 和审计 `baseline.adopted`。2026-10-28 wangwei794 在对话里确认、agent 代跑：joypaas 8 张、kafka-project 4 张收进真库，审计 seq 192–203 各一条，链从创世复算 203 条无断。kafka-project 的 `create-category-pin` 在切换点前没有提交，adopt 拒收 | 之后改过基线或晚于切换点才封的票，adopt 拒收，只能走闸门重新封 |

### E5 服务面

| 项 | 待办 | 状态 | 卡在 | 完成判据 |
|---|---|---|---|---|
| E5.1 | `idevd` 只暴露 stdio MCP | 完成 | `api/schemas/tools/*` + `schemas.MustTool`；`TestToolSchemasComeFromAPIContracts`；gate_request 仍薄包装 CLI | 工具面覆盖 run、step、delegation、lease、baseline；契约测试读 `api/schemas` |
| E5.2 | MCP 面没有 `gate approve` | 完成 | `TestToolsListCoversSurfaceAndOmitsGateApprove`：`tools/list` 无 `gate_approve`/`gate_reject` | `tools/list` 不含批准；agent 令牌调用批准被拒绝并留下审计 |
| E5.3 | SKILL 收到路由，agent 不再复述签字文法 | 完成 | 五个 agent 签字硬规则改为一行指针 → `chat-confirm-signoff.md`；`agents-check` PASS | 五个 agent 的签字字段改成指向 [chat-confirm-signoff.md](chat-confirm-signoff.md) 的一行；`agents-check` 仍绿 |
| E5.4 | 审计 span 由服务写入 | 完成 | `auditsvc.Export` + `idev audit export --run`；`trace.py append` 合并审计骨架、写盘失败 WARN/0 | run→step→delegation 在审计链上有序列；`trace.sh append` 变为导出，漏写不影响事务提交 |
| E5.5 | workspace 适配器做哈希和票定位 | 完成 | `adapters/workspace`：locate≡doc_home、manifest≡baseline_manifest.py、diff/head；CLI `workspace *` | 与 Python 对同一票目录输出同一 digest |

### E6 后置

要做须先有阶段 5 的服务面，并人决定启动。E6.5 只在 E2.5 的 go 车道与 python golden 对不上、而且解释不了时才开。

| 项 | 待办 | 状态 | 卡在 | 完成判据 |
|---|---|---|---|---|
2026-11-09 人确认启动 E6。逐项卡点实况（当日盘点）：

| 项 | 待办 | 状态 | 卡在 | 完成判据 |
|---|---|---|---|---|
| E6.1 | passkey 之后，P0 闸关掉 `AllowLowForHigh` | **机制验证完成，启用待人置位** | 凭证在位（`~/.idev/secrets/human.yaml`，2026-10-21 登记）；2026-11-09 红绿实测：未置位时 low 批 high 要求**降级放行**（downgraded:true + 审计入账），置位 `IDEV_REQUIRE_PASSKEY=1` 后同型批准**被拒**（weak-assurance）。启用只差把环境变量写进 shell 配置 | 置位后跑真票，`idev audit downgrades` 不再新增降级条目 |
| E6.2 | Postgres 跑同一套 storetest | **卡物理前提** | 本机无 psql / 无 docker（2026-11-09 实测）；驱动接线本身也未做。有 Postgres 实例前不动 | `IDEV_POSTGRES_URL` 指向真库时 storetest 全绿 |
| E6.3 | 质量门 qodana / e2e | **部分收口（2026-11-12）；qodana 仍卡外部工具** | #8 划来的两条残留之一「逐文件命中缺失」已收：`coding-tables.md` §2.4 函数级阈值（长度/参数/圈复杂度）进 `scripts/plugin/` 四语言插件，按 diff 命中文件逐文件报 `file:line` 落 `C#`；§2.4 L111 的「未配工具不硬造」已过时。仍缺的：qodana 深度方法复杂度（需外部服务）与 e2e 假 CLI/MCP 工具 | 占位拒绝语义保持，配置后真跑 |
| E6.4 | OIDC 多用户 | **卡身份源** | 需要一个真实 OIDC provider 对接；`adapters/oidc` 占位 | Resolve 走通一次真实交换 |
| E6.5 | shadow 双写比对 | **卡 E2.5 对不上** | 设计说只在 go 车道与 python golden 对不上且解释不了时才开；目前对得上，不启动 | 不适用（触发条件未发生） |

---

## 维护这页

做完一项就删掉它，不要留"已完成"的历史 —— 那是 [changelog](../state/changelog.md) 的事。
删项之后**检查编号引用**：P1/P2 的"卡在 #N"、架构表的"卡在 E…"会指错。

新增项写清**卡在什么上**，否则三周后没人记得为什么没做。

发现的问题如果已经有了修法，直接修，不要先记在这里。这页只放"要先有决定"或"要先有别的
东西"的事。改本层代码之前先扫 [failure-modes.md](failure-modes.md)。
