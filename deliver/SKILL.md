---
module: deliver
parent: idev
---

# Deliver 模块（评审密封 → 提测）

由 `idev` 按内容调起。本目录不是独立 Skill。  
阶段：`req-review` → `req` → `arch` → `code` → `test` → `done` ⇄ `ops`。  
先拷问密封**原始需求基线**；后面只许对齐，不许改写。红绿只调用 verify 模块。  
投产后的现象走 ops 模块（先分类，再 debug 或 handoff）。  
每阶段按 [experts.md](references/experts.md) 的产物质量、效率路径与拒过清单执行，不是扮演专家说话。
停哪里、怎么签、何时 `AUTO`：只认 [chat-confirm-signoff.md](../references/chat-confirm-signoff.md)。

## 本阶段 5 步（先做这些）

1. `session-context.py` → 只开 `OPEN` 行；S1 必开 grilling + [docs/SKILL.md](../docs/SKILL.md)。
2. 读本阶段票文件（`baseline` / `req` / `arch` / `review`…），边界不清先 grilling，勿自拷问。
3. 改产物；请签前 `check-feature.sh <feature> <stage>`（FAIL 看 HINT）。
4. 检查通过、没有未决分叉，就写下当前这一关；`aligned`/`done` 的 `by` 是人名。
5. `trace.sh append`；对话一行运行路径。

| Need | Doc |
|------|-----|
| 怎么用 | [references/how-to.md](references/how-to.md) |
| 契约 | [references/deliver-schema.md](references/deliver-schema.md) |
| 专家拒过 | [references/experts.md](references/experts.md) |
| 证据 | `~/.cursor/skills/idev/verify` |
| 投产后排障 | `~/.cursor/skills/idev/ops` |
| 拷问 | `~/.cursor/skills/grilling/SKILL.md`（缺则 `bash ~/.cursor/skills/idev/scripts/link-companion-skills.sh`） |
| 决策 | [0008](references/0008-deliver-conductor.md) · [0009](references/0009-deliver-baseline-seal.md) |
| 试运行台账 | [入口 state/ledger.yaml](../state/ledger.yaml) |
| 签字前检查 | [references/gates.md](references/gates.md) |
| 需求质量判据 | [references/req-quality.md](references/req-quality.md)（INVEST / SMART / 验收量化，拷问判据补强） |
| 唤起 / 停问档 | `~/.cursor/skills/idev/references/invoke.md` |
| 本轮决策观测 | `~/.cursor/skills/idev/references/trace.md`（入口统一写，本模块不另开账） |

## Hard rules

1. **不准跳阶段。** 无 `deliver.yaml` 从 `req-review` 建。
2. **grill 未闭合不准写需求通过。** 检查通过就在 req 末写 `sealed` + `req.accepted`，不问确认。基线就绪后可以起草拆解，不必先密封。未决问句只写 `<票目录>/grill.md`。`<票目录>` 只认 `python3 ~/.cursor/skills/idev/scripts/lib/doc_home.py --repo <仓根> --feature <feature> --key task`。`baseline.yaml` 仍有 `status: open` 或未清空 `objections` 时，关闭的 `grill.md` 不算数 → **自动唤起** `~/.cursor/skills/grilling/SKILL.md`，把本轮能问的一次问完；不准口头「差不多了」。
2a. **落笔前 frontier 必须已空。** 写需求通过之前，`grill.md` 必须在：`frontier` 与 `shared_understanding` 各自单独成行，正文有 `❓` 与 `➡️`。frontier 不是 `empty` → 不准写。`shared_understanding` 由这次落笔写成 `true`。不要先停一次「共享理解」再停一次密封。缺这份文件也不准把基线标成 `sealed: true`。
3. **密封后不准改 baseline 正文。** 下游只引用 `baseline_item_id`。要改原文：人写 `reopen_baseline`，回到 `req-review`。
4. **回退 origin 只能是 `req` / `arch` / `code`**（译法、方案、实现）。禁止用提测反馈直接改 goal。
4a. **阶段切换是新会话的边界（stage handoff）。** 阶段完成写 `deliver.yaml` 的 stage 新值即本阶段收口——上一阶段的证据已全部落盘，下一阶段**在新会话里继续**（长上下文与压缩会失真，恢复包零生成文本）。写完 stage 新值后，同会话 `next` 会打出 `STAGE_HANDOFF` 并拒绝派发新阶段的执行者（退出 2，非请签——是流程边界，同 human.gate）；新会话 `session-context` 后的首次 `record` 带 `--new-session` 消化该跳。恢复包：`<票目录>/workflow/resume.yaml`（HANDOFF 轮数线也会打）。
5. **编码必须衔 verify**；case 必须同时挂 `slice_id` 与 `baseline_item_id`。
6. **过专家拒过清单才能写这一关。** 清单不过就停，不要用「资深意见」绕过。编码 / 路由 / PIN 先过 `../conventions/` 对应类。
7. **检查没过不得写 `sealed` / `accepted` / `aligned`。** 检查过了、没有未决分叉，就按 [chat-confirm-signoff.md](../references/chat-confirm-signoff.md) 只写当前这一关。不问确认。解封须带「解除密封」或 `reopen`。
8. **试运行改本模块**：提案 + 拷问后只改真源 `~/.cursor/skills/idev/deliver/`。不要写回仓库。台账 [入口 state/ledger.yaml](../state/ledger.yaml)。
9. **尺是密封基线。** specs 只复述；和 baseline 打架就改 specs。verify 的 goal/non_goal 必须复制基线原文。
10. **停问按 `risk_tier`（默认 P1）与信号。** 见 [chat-confirm-signoff.md](../references/chat-confirm-signoff.md)。被本模块调用的 verify 不再为导体进化另停一次。
11. **写这一关之前必须跑结构检查。**  
    `bash ~/.cursor/skills/idev/scripts/check-feature.sh <feature> <stage> [--product <点名的产品>]`  
    再打印 [gates.md](references/gates.md)。脚本 FAIL 不准写这一关。  
    `req` 及之后：slice.must 原文锁 + 上一阶段 `semantic_gate`；`test` 维表六族须覆盖；`ops` 内含外送 Skill 检查。
12. **reopen：** `baseline.revision + 1`，旧 item id 不装新含义；下游 accepted 作废。
13. **`sealed` / `accepted` / `aligned` 必须带人名 `by:`。** 解析见 [chat-confirm-signoff.md](../references/chat-confirm-signoff.md)。禁止 `agent` / `ai`。
14. **编码只改 `arch.yaml` 里 `include: true` 的路径。** 其它脏文件写入 `review.md` 的 UNRELATED，不准顺手改。Review 落 `doc_home.py --key work` 的 `review.md`。编码规范节由 `idev-reviewer` 写，编码者自写不算。
15. **每阶段结束写票目录里的 `deliver-eval.md`**（件数，照 [deliver-eval.example.md](references/deliver-eval.example.md)）。路径仍由 `doc_home.py --key task` 决定。
16. **人写 `aligned` 之后进入 `done`。** 不自动 `promote`；人没提提升 / 巡检包 / promote 则不问。
17. **无当前停问点不请签，也不结束本轮。** 自测跑完且检查通过就写实现审核并进入提测，不另问要不要提测。用例计划不单独请签。跑证没齐就在同一轮继续跑。

## 阶段怎么走

进入 `req-review`、`req`、`arch`、`code`、`test` 时，先跑：

`python3 ~/.cursor/skills/idev/scripts/session-context.py --repo <仓根> --feature <feature> --scenario S2 --stage <stage> [--product <点名的产品>]`

打开每一行 `OPEN`。这些路径写入 trace 的 `extensions`（没有页就写 `extensions: []`）和 `opened`。没有 `OPEN` 就只走内核。点了产品名就传 `--product`，否则用仓 marker 的 id。声明了但文件不在时，这条命令和 `check-feature` 都失败。

### req-review（需求评审）

1. 对照 CONTEXT / ADR / 现有契约起草规格与 `baseline.yaml`（[baseline.example.yaml](references/baseline.example.yaml)）。落盘前打开 [docs/SKILL.md](../docs/SKILL.md)。未决问题写该票的 `grill.md`（`convention: grilling`）。存量仓不先补整仓规格。这张票只写这次有界变更，以及必须保持不变的现有行为。原则用已有规约和契约，不为了填满模板新写一套。**非阻塞的前提性认定**（不是阻塞分叉、但要留账的）写进 baseline 的 `assumptions`，每条写全 what / basis / check / if_false——没写怎么验证、不成立会砸到什么，就不算留账，机检会拦。阻塞项仍只走 `grill.md`，不进 assumptions。
2. 正确性、合理性、边界、细节、非目标：全部写成 `grill.md` 里的问句。文件放哪认 [docs/SKILL.md](../docs/SKILL.md)。`review_questions` 保持空列表。冲突不得默许。**每条 item 密封前先落到既有代码上**：`req-ground.py --feature <f> --probe` 先行（先 `codegraph-sync.sh --repo <仓根> research` 更新索引），grounding 五问（touches / impact / conflicts / boundary / direction）随 baseline 起草写进 item。写了就查：touches 无 `file:symbol` 锚、conflicts 挂了 grill.md 里不存在的问句编号，`check-feature` 拦。UI-only、纯文档票不写合法。全文 [agents/idev-deliver.md](../agents/idev-deliver.md)「需求要落到这个工程上」。

   **多角色视角再审（lean-review，每个阶段闸都跑）：** 需求密封前、方案交出前、代码审查、提测验收都跑，不看风险档。`python3 $IDEV/scripts/lean-review.py assess --feature <f> --repo <仓根> [--stage req-review|arch]` 打出本票**真正踩得到**的视角 SHARD 行（产品 / UI 设计 / 架构师 / 研发 / 测试 / 运维·SRE——需求评审不派架构师，那时还没有方案；有界面项才派 UI 设计；架构阶段产品、架构师、研发、测试、运维恒在），每行带该视角的**领域尺**。按行派独立子代理：每个视角的委派包用 `python3 $IDEV/scripts/lean-review.py brief --feature <f> --repo <仓根> --stage <阶段> --lens <视角>` 出，**原样转发，不要自己重写**（重写会丢掉检索下限、证据规则和 `KNOWLEDGE:` 行）。子代理回来后用 `lean-review.py land … --lens <视角>` 落盘，`ROUND COMPLETE` 之后才把 finding 并进问句；还开着就不算再审完。`check-feature` 在密封前查这一条：还有视角没回报就不通过。**先读尺再挑**。五律：引不出尺原文的问题删掉；问题必带失败场景（按现在这样走，哪里会先坏）与**条款出处**（违反的是尺的哪一句）；每条标注【阻塞】或【建议】；**零 finding 合法且要明说**——为凑数提的问题在 grill 轮被人识破，赔掉的是整个机制的信用；旧 finding 不推定本轮仍成立，参与过修复的镜头本轮更换。拿不到的事实回 `UNPROVEN(事实)`，导体用 `codegraph_context` / `knowledge.py search` 补完再进问句。每个视角**下结论前先做够知识检索**：先读尺，再用 `knowledge.py search` 至少检索 3 轮，每轮换一组关键词、读命中的原文、按读到的内容收窄下一轮；检索次数与出处写进回报的 `KNOWLEDGE:` 行，查不到就明说。**没有第一手证据不下结论**，拿不到的事实写 `UNPROVEN(事实)`。产出**全部转成 `grill.md` 轮的问句**（❓/➡️ 格式 + `来源：lean-review <视角>`），照常一轮问完，**不另开文件、不另请签**。
3. **自动唤起 grilling（硬）：** 本阶段一进入「定边界 / 清异议」就打开并执行 `~/.cursor/skills/grilling/SKILL.md`。按当前编制把能问的一次问完，每题带推荐答案，挂在选项上的后续写在同一轮。只有回答打开这轮没写到的新分叉才再来一轮。回答不是确认用语。推迟项写进 `non_goal`。`objections` 保持空。缺 grilling 先跑 `scripts/link-companion-skills.sh`。**禁止**用「自己拷问」或跳过 grilling 直接请签。问谁见 [chat-confirm-signoff.md](../references/chat-confirm-signoff.md)。开口前先分两类：**事实缺口自己查**（读代码、读契约、派子代理），查完把结果摊在问题旁边，不把能查到的事问人；**只有取舍问人**。诉求含糊时先摊**理解假说**——一句话说出「我理解是 X，依据是 Y，未确认的是 Z」，再问关键问题；假说被否定就同步更新草稿，不算已定目标。需求原话有转述空间的，逐字存进 baseline 的 `original_request`，澄清写进 goal/items，不回写原话。
4. 矛盾、冲突和不清楚对齐、frontier 空之后，不停在本阶段。直接起草拆解。需求通过在 `req` 末写下。
5. 规格与 `baseline.yaml` 交给人看时，同样告诉人可以在文里写 `@me:` 标注。grilling 是**你**发现分叉去问人；标注是**人**看完主动标 —— 两条路互补，都走完才算认知对齐。处置见 [annotate.md](../references/annotate.md)。

### req（拆解）

1. 只把密封 item 译成 slices，不增不减。
2. 译不清进 `open_questions`（只问理解）。想加义务 → `baseline-conflict`，停。
3. `check-feature.sh <feature> req`。认知已对齐就写 `sealed` + `req.accepted`（同一个 `by`），并写入 `shared_understanding: true`，然后进入 `arch`。译法上还有问题就再问一轮，不要拆成第二次点头。

### arch

需求通过后先交方案，把做法、契约、回退和还缺的信息摊开。不要只留 `arch.yaml` 里的一行 `approach`。用例文件这阶段不写。

1. **方案叙述** `<票目录>/design.md`（照 [design.example.md](references/design.example.md)）。六节都要有正文：目标、方案、契约、影响面、回退、用例。目标节照抄基线 `goal`。每条基线 item、每条 `case_intent` 都在文中点名。细到人能按节评审，不写实现代码。方案节顺着读能指出重点；业务落在带行为的类型上，不计划一串只有 get/set 的对象（[coding.md](../conventions/coding.md) 底线 4、5）。**交出方案时告诉人文件路径，并说明可以直接在文里标注** —— `<!-- @me: ... -->`（md）或 `# @me: ...`（yaml），比在聊天里复述十处要改的地方更不容易漏。下一轮先 `python3 $IDEV/scripts/annotate.py scan --feature <f>`，逐条处理、`settle` 留处置、把 `@me:` 改成 `@done:`，**原文一个字不动**。`check-feature` 在 `arch` 查这三条。全文 [annotate.md](../references/annotate.md)。
2. **机读方案** `arch.yaml`。`approach` / `non_approach` 都要有。`case_intents` 挂 `baseline_item_id`。**`outside_impact`（可选，arch 起草时算）**：include 路径的符号跑 `codegraph_impact --depth 1`，列出**与本次改动直接相连但未声明 include 的调用方**——这是人在签字前唯一能看到「方案漏了哪些邻居」的时点（吸纳自 Birdview outside-scope impact 层；编码后 reviewer 的影响面提示是第二道，不是替代）。每条要么纳入 include、要么在 `design.md` 影响面节写明为何不动它（写明路径与理由），`check-feature.sh arch` 对未处置的条目打 SIGNAL。方案若「更好」但超出基线 → 拒过，不改基线。切片里已有 ≥2 分支且还会增、协议要挡 SDK、创建方式互斥这类**编码期才扫 §1 的场景信号**，架构期已看得见的就写进可选字段 `pattern_hints`（`{slice_id, signal, candidates}`）：**候选预判，不是授权**——编码 §0 仍独立对表，零命中即推翻。变更量可预估时写可选字段 `size_budget`（净增行 / 新增文件 / 触及文件），编码超预算在 `review.md` 写一句为何超。两字段空着合法，小变更不预判。
3. **先审影响范围内已经存在的问题，再请人评方案。** 范围是 `impact_candidates` 里 hop ≤ 1、这次方案要碰到的路径，不是整仓，也不是当前分支 diff（本需求的代码还没写）。Java 对这些路径跑 `python3 scripts/lib/java_hygiene.py --repo <仓> <路径…>`。`problems-scan.sh` 和 `lang-scan.sh` 只看 diff，这一步覆盖不到；同一批规则直接读这些文件，把 `file:line` 记下来。读不到就写 `UNPROVEN`，不能当成没有问题。结果写在 `design.md` 的 `## 前置`，放在 `## 目标` 之前。六节仍都要有。
   行数按文件加总，写进这一节。**需求行数**只计为基线 goal 必须新增或改写的行，原样留下的不算。**既有问题行数**只计把范围内的规范、质量问题改掉要动的行。比例是既有问题行数 / 需求行数；需求行数是 0 时不除，当作和本次改动分不开。小于 1/5 是既有问题行数 × 5 < 需求行数。
   **重大缺陷**是行为与已有契约或调用方可见结果不符、会写错或丢掉数据、会让这次验收不可信，或有安全问题。不改变对外行为的规范、可读性、内聚、未使用、重复，不算重大。
   每一条都写明位置、是规范还是缺陷、行数。分得开是指能指出哪些符号只属于需求、哪些只属于既有问题，不会落在同一处改动里。比例小于 1/5、又落在本需求必须改的同一处的，可以随本次改掉，方案里单独标明，不写成基线新义务。边界分得开的不放进 `include`。
   前置节的既有问题按上面的判据决定，不另开一次架构签字。没有重大缺陷，并且（比例小于 1/5，或者和本次改动分得开）→ `scope_debt.decision=mark`，只在方案里标明。有重大缺陷，或比例达到 1/5 且边界分不开 → `decision=fix-first`，并按下面的子需求另开一张票。两条都能用证据判定时直接写 `decision`，不写 `pending`，不问人。行数是 `UNPROVEN`、分不开定不了、或重大缺陷定不了时，`decision` 写 `pending`，`recommend` 写倾向，作为 B 类信号并进当前编制的一次决策包（[chat-confirm-signoff.md](../references/chat-confirm-signoff.md)）。选项只有「先修」和「本次不修」。一条都没有时 `decision` 写 `mark`。`pending` 未决时不写 `arch.accepted`，不进入本需求编码。
4. **先给整包。** 不要在交出方案之前先开一轮必答拷问，也不要为了过门造一个问句。有矛盾、冲突、不清楚或未决分叉才打开 grilling，问句写在 `grill.md` 的 `## arch` 轮。没有这些就不写这一轮。需求轮的 `frontier` 保持 `empty`。要不要先修既有问题，不是这种方案分叉，不写进 `## arch`。`--stage arch` 的视角（产品 / 架构师 / 研发 / 测试 / 运维，有界面项时加 UI 设计）在这一步之前派完，架构师视角恒在其中；委派包用 `lean-review.py brief --stage arch --lens <视角>` 出并原样转发，回报用 `lean-review.py land` 落盘，`ROUND COMPLETE` 才算派完；`check-feature.sh <feature> arch` 在签字前查这一条，还有视角没回报就不通过。finding 并进 `## arch` 轮——不因再审另开停点。
5. **架构范式自查**：按 [canon.md](../conventions/canon.md) §1 协议扫 §2 信号与 §4 念头，§5 必答 A1–A8，§7 模板记账；答不出的项标 `UNPROVEN` 并写进 `design.md` 的方案节。真有分叉就在 arch 轮里问完。**A3 的被拒方案不是档案**：在方案节写一句**反向判据**——哪条证据出现（哪条 case 红、哪个原型实验出什么结果）就推翻当前方案、切到被拒方案。判据先于实验写明：观察什么、怎么算通过、什么结果改变选择。**票级反例三问**（来自计划审查的反例构造，拆 slice 后、写 `arch.accepted` 前各问一次）：① **合并验收掩盖**——同票多条验收并成一项后，单个身份/边界/失败分支的失败还能被单独看见吗？看不见就拆回独立 case；② **可启动性**——每张 slice 能否只凭密封基线 + 自己的 scope 开工，不用等一张「无关后票」？要等就把它挪到那之后；③ **联合验证盲区**——各票全过、集成层反而违反基线的那条缝，有没有一条 case 盯着它？没有就在 `case_intents` 补一条跨票 case（写明它盯的是哪条缝）。**分层归属两问**（方案涉多模块 / 多层时）：① 每层职责与依赖方向钉死了吗（哪个动作归 Service、哪个归 DAO、哪个过网关——T4 依赖方向 / A2 依赖图）？② 跨限界上下文 / 模块的调用都走显式契约吗（不直捅对方内部——C15，跨上下文只经防腐层或显式接口）？**方案要改的既有结构，说不清「它为什么长这样」就先读引入它的记录**（`git log --follow <文件>` / blame 定位引入 commit，引用作者原话，自己的推断标为推断；A7「沿用了哪些现有做法」由此有查法）。读不到记录（迁移来的、历史丢失）写 `UNPROVEN`，不猜。**方案引用外部组件 / 依赖服务的特定能力时，三问进方案节**：声明的是什么（依赖声明 / 锁定文件）、实际是什么（目标环境解析结果 / 部署版本）、差异影响哪条设计。资料核对过的主张与**目标环境跑过学习测试验证**的行为分开写（F2 的「先读源码」防幻觉，这层防**版本漂移**：声明 2.x、锁定 2.3、环境跑 2.1 各说各话）。差异说不清 → 最小实验，写明什么结果改变方案。多步骤业务流程或服务协作先分析工作流：标出真正必须串行的边；可并行事项不得因实现顺序变成隐式调用顺序，对象在任一可调用时刻保持有效状态（T3 / T4 / T10 / C23）。出现实时/流式/推送需求时，先声明传输机制选择（XHR/fetch vs SSE vs WebSocket vs WebRTC）及被拒方案，写明「单向还是双向、二进制还是文本、要不要 P2P、延迟与电量预算」；不默认轮询，不把 WebSocket 当 HTTP 的万能替代。
4a. **领域建模透镜（涉及新概念时）**：本轮引入新领域概念 / 跨模块术语时，先过 [conventions/domain-modeling.md](../conventions/domain-modeling.md) 建通用语言；术语不一致先对齐再出方案，术语表随票走。无新概念可跳过。
6. `check-feature.sh <feature> arch`。方案已经摊开，没有未决分叉、矛盾、冲突或不清楚，前置节已写明、`scope_debt.decision` 不是 `pending` 之后，就写 `arch.accepted` 并进入 `code`。`decision` 是 `fix-first` 时，子需求还没 `done` 就不写这次通过，也不进入本需求编码。这次通过不包含用例计划。

`decision` 写成 `fix-first` 时（判据唯一，或人在决策包里选了先修），子需求另开一张票，走 S1，从 `req-review` 起，不走 `lite-change`。goal 只写前置节里要先修的那些条。non_goal 写明不做父需求要加的行为。有重大缺陷的是缺陷修复；只有规范和质量的是重构。这张票自己交详细方案。用例覆盖变动前和变动后：缺陷修复是变动前红、变动后绿；重构是变动前就绿（锁住不能变的行为）、变动后仍绿。可执行用例仍在它自己的架构通过之后写。父票 `scope_debt.child` 写这张票的 feature，`decision` 写 `fix-first`。子需求 `done` 之后，父票按修完的代码重算影响面和行数，再交父需求的方案。没有未决分叉就写架构通过。

### code

阶段开始按 [coding.md](../conventions/coding.md) 做。阶段结束用实现审核。达不到就改到通过，再进入提测。与基线或方案矛盾、冲突或不清楚才停。

1. 只改 `include: true` 的文件。写 `review.md`（[review.example.md](references/review.example.md)）。尺只认密封基线、方案和 slice。勾选、任务完成标记和「已经实现」都不是证据。少做和部分补上；多做删掉；与基线相反 → `baseline-conflict`，**停**，不准改基线或方案去迁就代码。已经对齐就不要再添剩余工作。方案没点名的路径不算这次范围。前置节写明不进本次的既有问题，不放进这次 diff。方案写明随本次改掉的，在 `review.md` 标明是既有问题，不写成基线新义务。
2. **写前匹配、写中纠正。** 打开 [coding.md](../conventions/coding.md) 文首底线与 §0；扫表时再开 [coding-tables.md](../conventions/coding-tables.md)。用本轮变化扫 §1，命中第一行就运用，禁止行当场拒绝。每新增函数扫 §2，命中当轮改掉。底线：不把问题做复杂；关键路径当轮写异常处理与降级；无依据的代码不写；逻辑和注释顺着读能指出重点；不新开只有 get/set 的业务类型。
3. **独立 Review。** 编码之后，与用例、自测、验收索引同一波委派 `idev-reviewer`，只写 `review.md` 的编码规范节；先 `lean-review.py assess --feature <f> --stage code` 把镜头清单（dev / test / ops·SRE，各带领域尺）附进本波 reviewer 委派包，同一上下文按镜头过——**不另派子代理、不第二波**；finding 写 `review.md` 的 I*/P#，走既有 `review.fix`，不问人（`审查者: idev-reviewer`，`文件与行数` 带数字）。按 [coding-tables.md](../conventions/coding-tables.md) §3.8 跑 `bash ~/.cursor/skills/idev/scripts/coding-scan.sh <repo>`。这一波汇合后、请实现审核之前，`I*` 由 `review.fix` 改掉（`accept_all_findings`），没有 `I*` 则这一步 `SKIPPED`，证据指向 `review.md`。不另设人闸。
4. **架构通过后在同一轮连续做完这些事，中间不请签、不等「继续」：** 跑证还没齐就继续跑，不把「补跑证 / 再审查」写成 `next`。编码之后同一波做完四件：按 `case_intents` 起草 `verify/plan.yaml`（每条意图一条 case，`goal` 复制基线），自测只写 `verify/selftest.md`，审查只写 `review.md`，验收索引只写 `verify/accept.md`。要加一条 case，先补 `case_intent` 和 `design.md` 的用例节。计划无 `SIGNAL` 记 `AUTO`（每个档位）；有 `SIGNAL` 先记下，不要为此停下来。然后改掉 `I*`。`review.fix` 之后再跑一次 selftest：把 case `status` 回写 `verify/plan.yaml`，并重写 `verify/selftest.md` 和 `verify/accept.md`。这一步的跑证才算数。`check-feature.sh <feature> code` 通过、复跑有跑证、且审查者已写入之后，就写 `semantic_gate.code` 并把 `stage` 改为 `test`，同一轮进入提测。不另问要不要提测。
5. 实现/译法问题回退 `code`/`req`/`arch`，重跑向后。

### test

阶段开始按提测维表做。阶段结束用提测验收。达不到就改到通过，再写 `aligned` 并 `done`。矛盾、冲突或不清楚才停。

1. 用例证明基线 item。疑问拷问理解，答案不得写成新 must。
2. `mode=test`。`check-feature.sh <feature> test`。跑完检查通过就写 `aligned` 并 `done`。人没提提升 / 巡检包 / promote 则不问巡检包。

### done

基线仍密封。新一轮要改原文必须 reopen 评审。  
投产后的现象、巡检、回退：交回入口走 ops 模块，不要在本阶段口头改 goal。

### ops（投产后；由 ops 模块执行）

当前已是 `done` 才能把 `deliver.yaml.stage` 写成 `ops`。交付中途的现象就地 verify `debug`，不准跳到 `ops`。  
回退 origin 仍是 `req` / `arch` / `code`。关闭且无回退 → 回到 `done`。

## 不要做

- 拆解或编码时改 goal / items
- 用测试用例发明需求
- 跳过 req-review
- 扮演专家空谈而不走拒过清单
- 口头改需求继续向后做
- 结构检查 FAIL 仍请人签字
- 改 `include: false` / UNRELATED 文件
- 前置节有既有问题，却不经人选择就写成标明或先修
- Agent 代填 `by`
- 把投产现象当成新需求改 baseline
