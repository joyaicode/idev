# 根因分析的十条强约束

> 根因分析最危险的不是「没有答案」,而是**「给出一个听起来合理但无法验证的答案」**。

这页是那句话的机检版本。十条约束各自挡住一种「看起来对」的错法,
全部由 `hypothesis.py check` / `instrument.py check` 与 `delegation.py` 执行。

---

## 一、十条

| 约束 | 挡什么 | 机检 |
|---|---|---|
| **服务名必须有来源** | 凭记忆说出一个服务名,然后围绕它推理一整轮 —— 而它可能不存在 | `facts-sourced` |
| **时间窗必须可追溯** | 把时间范围放宽到「正好能解释现象」,无关证据就卷进来了 | `window-without-source` |
| **调用链必须穿透** | 把中间服务的报错当根因 —— 它往往只是在转述上游的失败 | `root-cause-not-terminal` |
| **关键判断至少双证据** | 单一信号配上一个说得通的故事 | `proven-needs-two-sources` |
| **快照不等于根因** | 现象发生过 ≠ 解释了为什么 | `proven-needs-code-evidence` |
| **排除也要举证** | 排除了但没写依据,下一轮重走同一条路 | `disproven-needs-proof` |
| **插桩必须登记** | 绕过台账加临时日志,取证通道变成无边界的改代码 | `unregistered-instrument` / `instrument-registered` |
| **收尾必须清零** | 修完了,桩还留在代码里 | `instrument-residue` |
| **证据充分性** | 与结论不矛盾 ≠ 别的解释已排除;证据恰好装得下这个故事,其余候选从未被关上 | `proven-needs-sufficiency` |
| **台账外不许立论** | 在 rootcause-*.md / ops.yaml 里立 H# 并取证,而假设台账只有第一波的条目 —— 机检一条都没跑到,「瞎猜」就藏在这条缝里 | `evidence-orphaned` |

### 服务名必须有来源

只能来自:**系统拓扑**(`codegraph_*`)· **工具返回** · **源码** · **用户输入**。

`FACTS:` 要点名是哪一类,不能只写一个名字。一个凭经验编出来的服务名,
是后面整条推理链的第一环 —— 而那一环是空的。

### 时间窗必须可追溯

只能来自**问题发生时间** / **告警时间** / **数据更新时间**。

```bash
python3 scripts/hypothesis.py set --feature <f> --id H1 \
  --window "2026-10-15T09:00..2026-10-15T09:30" --window-source "告警时间"
```

写了窗口却不说来源 → FAIL。**随意扩大时间窗**是把无关证据合理化的常见手法。

窗口与变更记录的关联不靠手查：`suspect-changes.py --repo <仓根> --window <from>..<to>
--window-source <上述三种之一>` 列出窗口内会进产物的变更文件（`--artifact` 给了产物路径
再与产物差异取交集），每条附可照抄的 `hypothesis.py add` 建议行。**它只提名，不立案**：
嫌疑文件仍要假设台账与红绿闭环，「动过」不证明「为什么」。

产品仓建过 code-review-graph 图时（见 external-tools.md 第九节），提名清单可用
`code-review-graph detect-changes` 按 **churn（历史变更频率）** 补一个排序信号——时间窗
提名「谁动过」，churn 排序「谁老在动」：长期热点文件优先论证。churn 与 risk_score 只当
排序信号，不改变提名与立案规则；无图时照常只用 suspect-changes。

### 插桩必须登记、收尾必须清零

运行时取证走有界通道：`instrument.py add` 先挂到一条 H# 上（没有假设拒登），日志里带
`IDEV-DBG <I#>` 标记，`sweep` 双向对账（未登记的标记、登记了却消失的桩都 FAIL）。
修复验证后逐条移除并 `set --status removed`；`check` 有 active 即退出 1，收尾闸与
`check-feature` 的 ops 段都吃这个结果。**没有登记的临时日志 = 未走通道的改代码。**

### 调用链必须穿透

原则上要追到**数据库 / 缓存 / 消息系统 / 第三方 / 明确的业务输入异常**。
**中间服务不能作为唯一根因。**

根因落在「某某服务返回空」这类描述上会给 WARN —— 它报错往往只是在转述上游。
确实追到底了,就在 `claim` 里写明是哪一类终端原因。

### 关键判断至少双证据

两类**互相印证**的证据:错误日志 × 监控异常、代码路径 × 配置变更、trace × 发布记录。
**单一信号只能标 `open`**,不能 `proven`。

识别的证据类型:`code`(file:line)· `log` · `metric` · `trace` · `config` ·
`change`(发布/变更/回滚)· `repro`(用例)。

双证据应来自**不同维度**（告警 / 日志 / 调用链 / 监控 / 中间件 / 变更 / 代码——工具矩阵见 idev-ops 定义与 external-tools.md）；观测工具只做取证，工具返回不当根因。

### 快照不等于根因

一条日志证明**现象发生过**,不证明**为什么**。`proven` 必须有 `code` 级证据
(`file:line`)解释机制 —— 见 [boost.md](boost.md) 4.1 的证据分级。
页面回执同样只是现象；下一步从现在的页面重新取证。

### 排除也要举证

`disproven` 要写 `--note` 说明怎么排除的,或挂证据路径。没有依据的排除,
下一轮会重走这条路 —— 而**排除的记录正是为了阻止这件事**。

### 证据充分性

「证据与结论不矛盾」和「别的解释已被排除」是两回事。`proven` 要用
`--sufficiency` 写明:**现有证据排除了哪些相邻猜想、还缺什么才敢下这个结论**。
排除不了的退回 `open`,不要标 `proven` —— 一个恰好装得下这个故事的说法,
和一个其余候选都关上了的结论,在外观上没有区别,充分性说明就是那个区别。
现在不验、留了理由、下轮可捡回的候选用 `parked`(必须带 note,`parked-needs-note`
机检);proven 与 parked 并存时,sufficiency 必须点名 parked 未排除及理由,否则 WARN。

### 仲裁不充当证据（2026-12-30，轮循环协议）

根因轮之间的核对由导体做:有充分证据的结论可以**仲裁**其余假设的目标调整——
`set --claim` 改写命题(仅 open 可改,旧 claim 自动存进 note)、`add` 派生立案、
`disproven`/`parked` 收口,note 带 `r<n>` 留痕轮次。但**仲裁只调目标,不充当证据**:
仲裁动作只写 note/claim/case,从不向 `evidence[]` 追加「H# 说过」的条目——
evidence 只能来自分片带回、能被别人打开的真实路径,`proven-needs-two-sources`
照常机检。「另一片的结论不是证据」红线不因仲裁松动。

### 维度提名必须经 merge 立案

维度波分片(`dim-log`/`dim-trace`/`dim-hotspot`/`dim-middleware`/`dim-change`/`dim-code`)
只取证与提名,**不立案、不出 status**——分片写 `nominations`,立案由导体的
`fanout.py merge` 落成 open 条目(suspect-changes `--ledger` 同语义)。维度片没有
红绿权:proven 归 verify 模块。分片碰 `hypotheses.yaml` 由 guards 指纹拒绝。
零事实合法且要明说——「本维度查不到」本身是事实,写明它,不要凑。

---

## 二、根因报告先回答三问

报告不是一篇推理,是三个答案 + 证据链:

| 问 | 字段 | 内容 |
|---|---|---|
| **根因是什么** | `claim` + `evidence` | 异常服务、根因类型、代码位置或配置项 |
| **影响是什么** | `impact` | 影响范围、异常时间窗、受影响业务或数据 |
| **建议怎么做** | `remedy` | 修复建议、验证方式、回滚或止损动作 |

后两项缺任何一项 → FAIL。**只说根因是什么,拿到它的人不知道下一步做什么。**

`UNPROVEN` 时三问也要答：`impact` 写「现象未证实 + 观测域数据状态」、`remedy` 写替代取证路与授权缺口——拿到报告的人知道下一步做什么，这本身是交付物；「查不到」不是白跑的理由。

结构化输出比长篇推理更利于复核 —— 这也是为什么回报格式是字段,不是散文。

---

## 三、经验沉淀:候选 ≠ 权威

有效的排查路径和关键证据先成为**候选经验**,不直接入库。

```bash
python3 scripts/lessons.py add --feature <f> ...      # 记成候选(六问必答)
python3 scripts/lessons.py promote --id L1 \
  --by <人> --repro <复现证据>                         # 人确认 + 复现才入库
python3 scripts/lessons.py recall --scope <域>        # 下次排查前召回
python3 scripts/lessons.py retire --id L1 --why ...   # 过时就清
```

```
一次排查 → 候选经验 → 旁路复现 → 人工确认 → 入库复用
```

**一条可复用经验至少回答六个问题**,否则它只是过程日志:

| 问 | 字段 |
|---|---|
| 在什么范围内 | `scope`(系统 / 业务域 / 节点) |
| 什么现象下 | `symptom` |
| 依据哪些证据 | `evidence` |
| 采取什么动作 | `action` |
| 得到什么结果 | `outcome` |
| **何时不适用** | `not_when` —— 最常被跳过,而它正是边界 |

`not_when` 必填不是形式。**没有边界的经验会被用在它不成立的地方** ——
那正是一条正确经验变成错误经验的方式。

### 决策步:冻住首错之前

原则来自 [ai-agent-book 第七章](https://github.com/joyaicode/ai-agent-book/blob/main/book/chapter7.md) 的轨迹前缀。只给这条经验多一组字段。不另建会执行 Agent 的回归运行器,不用分数决定 `promote`。端到端红绿仍走 verify。

没有可冻结的决策步时不要写。依赖没装上、网关没装配,六问就够。

有决策步时 `add --prefix <yaml>`。`check` 拒绝缺项,手改同样拦。召回把可接受动作和禁止动作印成约束,仍然不是答案。

| 字段 | 记什么 |
|---|---|
| `goal` | 这次任务要办成什么 |
| `env` | 环境 |
| `agent` | 当时的 agent 版本 |
| `tools` | 当时的工具集版本 |
| `before` | 首错之前的上下文,台账根下的一份非空文件 |
| `first_error.step` | 首错步 |
| `first_error.kind` | `message` 或 `tool` |
| `first_error.category` | 失败类型 |
| `first_error.evidence` | 能指回那一步的原文 |
| `first_error.cause` | 最早、且能解释后面一串失败的那一下 |
| `first_error.consequence` | 其后的连锁,不算另一条主因 |
| `accept` | 可接受的下一步,至少一条 |
| `forbid` | 禁止的下一步,至少一条 |

`user-correction` 和 `failed-action` 没写 prefix 时,`check` 警告,不因此失败。纯事实不用为了消警告去编一组动作。判分口径分开:`accept` / `forbid` 只依 `before` 里当时可见的证据判,把只有事后才知道的信息写进 `accept`,`check` 拒绝时打 WARN,与 prefix 缺席同级。

### 召回只给建议,不给答案

`recall` 输出的形状是「出现 X 时先核对 Y,若 Z 则不适用」,不是「原因就是 Y」。
用它的 Agent 仍要回到当前证据自己走一遍,十条强约束照常生效。

**一条短路掉证据链的经验,比没有经验更糟。**

同一 `scope` 上动作不同时，`recall` 打出 `CONFLICT`，被 `--top` 截掉的那一条也列出。不改旧行，也不只留较新的一条。`check` 只警告。

### 门禁在读取时也校验

手工把 `candidate` 改成 `authoritative` 会被 `lessons.py check` 识破:
它重新验 `confirmed_by` 是不是人、`repro` 在不在。写入时的门禁挡不住绕过写入的人。

**为什么不能直接入库:** 错误的结论一旦进了经验库,会被后续分析反复引用 ——
一个错误变成一类错误。这条和本层既有的规矩同源:提案 → grill 拷问 → 人确认用语 → land,
见 [feedback-loop.md](feedback-loop.md) 第五节。

从轨迹提炼之前，先看学习信号够不够、这句话该写到哪里。全文在 [self-evolution.md](self-evolution.md)「学习信号写到哪里」。

`ticket-metrics` 的「签字后被推翻次数」就是这条链没把住时的事后信号。

可重跑脚本不记在这本账上。命令和门禁只在 [sediment.md](sediment.md)。

---

## 四、这些约束不保证什么

全绿只说明**答案是可验证的形状**,不说明它是对的。

一个满足六条约束的根因仍可能错 —— 两类证据可以同时指向一个巧合,
穿透到数据库也可能穿透错了那张表。所以:

**根因仍要用例证明** —— 在用户那条现象上红过、修完绿、`blast.guard` 保住邻居。
见 [boost.md](boost.md) 4.3。

机检挡住的是「听起来合理但无法验证」,人要挡的是「可验证但验错了」。
