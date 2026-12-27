# 准确率:从 Cursor / Claude Code 借来的机械护栏

这两个 agent 在编码、测试、根因上准,主要**不是**因为 prompt 写得好,而是因为**工具边界上有
硬约束**:

| 它们的护栏 | 挡住了什么 |
|---|---|
| `Edit` **拒绝**编辑本轮没 `Read` 过的文件 | 盲改 —— 凭印象改一个没看过的地方 |
| `Edit` 要求**唯一精确字符串**,匹配不上就失败 | 改错位置而不自知(静默改坏) |
| plan mode:**先定方案再动手**,人点头才做 | 做完才发现方向错,整轮白费 |
| checkpoint / rewind:每次改动**可撤销** | 搞乱了无法回退,只能手工补救 |
| 独立工具调用**一条消息里并发** | 五次顺序 grep 的等待 |

这些都是**机械的**:不依赖 agent 自觉,不依赖它记得某条规矩。

我们这一层的对应杠杆是**回报契约 + `delegation.py` 的机检**。所以下面把那几条护栏翻译成
「声明 + 机检」,而不是翻译成「请你注意」。

**代价要说清:** 回报字段变多了。但替代方案是 agent 静默做错事,然后你花十倍时间找原因。
每个字段都是一行,而且都能被机器判 —— 不是写给人看的仪式。

---

## 编码:四条护栏

### 1. 先定范围,再动手(`SCOPE` ↔ `CHANGED`)

plan mode 的本质不是「加一步确认」,是**让方案在动手前就是显式的**。

`idev-coder` 动手前写 `SCOPE:`(这轮打算改哪些 file:symbol),完事写 `CHANGED:`。
机检 `scope-held` 比较两者:**`CHANGED` 里有 `SCOPE` 之外的文件就 FAIL**。

这挡的是**范围蔓延** —— 编码 agent 最常见的失效:本来改一处,顺手又"优化"了三处,
其中一处破坏了别人的假设。`conventions/coding.md` 的「只改 `include: true`」是同一个意思,
但那是 prompt 级的;这一条是机器判的。

### 2. 读了才改(`READ` ↔ `CHANGED`)

Claude 的 `Edit` 在工具层强制这件事。我们在回报层:`READ:` 列出改之前读过的
`file:symbol`,机检 `read-before-change` 要求 **`CHANGED` ⊆ `READ`**。

改一个没读过的地方,十次有九次是按文件名或函数名猜它在干什么 —— 而
[boost.md](boost.md) 第零节的全部要点就是:**名字和文档都不可信**。

### 3. 报锚点,不只报文件(`file:symbol`)

`Edit` 要求唯一字符串的用意是**失败要响**:匹配不上就报错,绝不改到相邻的相似位置。

所以 `SCOPE` / `READ` / `CHANGED` 都写 `路径:符号`,不要只写路径。
「改了 `service.py`」没有信息量,「改了 `service.py:resolve_token`」才让导体能核对。

### 4. 每次委派可撤销(`REVERT`)

checkpoint 是 Claude Code 和 Cursor 都有的东西,我们**原来什么都没有** —— agent 把代码改乱了,
你只能手工找回来。

改代码的委派必须给 `REVERT:`:动手前的 base commit,或 `git stash` 的 ref。
机检 `revert-anchor`:**`CHANGED` 非空却没有 `REVERT` 就 FAIL**。

```bash
git rev-parse HEAD          # 动手前记下来,这就是 REVERT 的值
```

这一行让「这个 agent 干的事全部撤掉」变成一条命令,而不是一次考古。

---

## 测试:先红后修

`conventions/evidence.md` 第 4 步原文就要求「先设计用例,再编码」,第 5 步要求根因
「能用用例红/绿切换」。但它以前只在散文里。

`review.fix` 这类**修复**步骤的回报必须有 `RED_FIRST:`:修之前那条用例红过,以及它的日志路径。
机检 `red-first`。

**为什么只对修复类要求:** 实现新功能时没有"原现象"可红。但修一个 bug 而没见它红过,
你其实不知道自己修的是不是它 —— 这是 `evidence.md` 整页在反复说的那件事。

另外两条已有的不重复:维度表先铺满骨架(`verify.plan`)、失败签名归一化 + 有界修复红线
(`failure_signature.py`,红线定义在 [evidence.md](../conventions/evidence.md) 第 5 步)。

---

## 根因:二分 + 把猜测浮出来

### 二分定位

Cursor / Claude Code 的 agent 在"这问题哪来的"上强,很大程度靠**二分**而不是通读。

**本次会话的真实例子:** `smoke.sh` 报 `line 867: unexpected EOF`,而真正的错在 530 行附近。
我扫引号配对、查段结构、看文件末尾,全都「看起来对」。换成二分立刻定位:

```bash
for n in 150 350 445 560 605; do
  head -n $n scripts/smoke.sh | bash -n 2>&1 | grep -q matching && echo "$n 有错"
done
```

两轮就把范围缩到 15 行。可用的二分维度:

| 维度 | 怎么二分 |
|---|---|
| 哪次提交引入的 | `git bisect start <坏> <好>` |
| 文件哪一段有问题 | `head -n N` + 复跑(语法/加载类问题) |
| 哪个配置项导致的 | 砍掉一半配置再试 |
| 哪条 case 污染了状态 | 只跑前一半 |
| 哪个依赖的版本 | 锁一半版本再试 |
| 传递链哪一段变了 | 工具参数/字符串级不一致时，沿「文件原始字节→工具返回→序列化→上下文→生成→解码→解析→匹配」找第一处意外差异，修复落在差异首次出现的那一层 |

**判据:当「通读找原因」超过两轮没有收敛,换二分。** 通读的成本随代码量线性涨,
二分是对数的。

### 把猜测浮出来(`ASSUMED`)

这是 Claude 的一个实质优势:**它会说「我不确定」**,而不是把猜测写成结论。

`ASSUMED:` 列出这轮做了什么假设(没验、但结论依赖它)。写「无」也算交代。
机检 `assumption-declared`。

效率上这是**净赚**:导体只需核那一条假设,而不是把整份回报重验一遍。
它也防住一类隐蔽错误 —— agent 推理每一步都对,只是最开头的前提是猜的。

---

## 效率:批量只读探测

Claude Code 的做法:**独立的工具调用放在一条消息里并发**。五次顺序 `Read`/`Grep` 是五倍等待。

| 不要 | 要 |
|---|---|
| grep 一次 → 看结果 → grep 下一次 | 一条消息里发完所有独立的 grep/read |
| `codegraph_search` → `node` → `callers` → `callees` 四连 | **一次 `codegraph_context`** 就返回入口 + 相关符号 + 关键代码 |
| 读完一个文件再决定读下一个 | 能一起定的路径一起读 |

codegraph 的 MCP 说明里原话就是:`codegraph_context` 是 PRIMARY,一次调用顶四次链式调用。

一次读多个文件没有合并成本。同一 `group` 且 `writes` 不相交的委派是先订死写集再并行，可以同一轮派出去。`fanout.py assess` 对自测、用例设计、用例执行、根因再做一次按需拆分：少于两片、写集相交、或同一 Maven 模块没有 `runner.parallel: true`，就保持一个 agent。没有这份写集的多开 run 仍然不做。

批量仍不是门禁。`scripts/turn-budget.py` 判的是无正文回合、未先开口的长命令、`claude -p` / `agent -p`，以及把 selfcheck、golden、gate-channel、lease-channel、healthcheck、agent-smoke 的等待设到 30 秒以上。默认连续超过 8 个无正文回合即失败。第 5 条（只读合并）也判：一段里只读调用够 `--min-reads`（默认 6）条，而平均每个带只读的回合不到 `--min-ratio`（默认 1.5）个，报 `serial_reads`；Cursor 与 Claude Code 两种转录格式都读，`Shell` 和 `Bash` 是同一个工具。

---

## 这几条分别落在哪

| 护栏 | 字段 | 机检 | 谁 |
|---|---|---|---|
| 先定范围 | `SCOPE` | `scope-declared` · `scope-held` | coder |
| 读了才改 | `READ` | `read-before-change` | coder |
| 可撤销 | `REVERT` | `revert-anchor` | coder |
| 先红后修 | `RED_FIRST` | `red-first`(仅 `review.fix`) | coder |
| 浮出猜测 | `ASSUMED` | `assumption-declared` | coder · ops · reviewer · verifier |
| 二分 | — | 无(是方法,不是字段) | ops |
| 批量探测 | — | 无(是效率,不该做成门禁) | 全部 |

后两条刻意**不做机检**:二分是该用时用的方法,批量是习惯。把它们做成门禁只会产生凑数的
声明,而不是真的用了 —— 那正是 [failure-modes.md](failure-modes.md) 反复警告的那种假绿。

---

## 工具不改口

原则来自 [joyaicode/ai-agent-book 第四章](https://github.com/joyaicode/ai-agent-book/blob/main/book/chapter4.md)。只约束现有命令的参数、说明和重试。不新做工具发现。

- 参数原样交给实现。要做规范化，返回里写明改了什么。
- 截断写明省略了多少、怎么读剩下的。`context-stage.py load` 的 `TRUNCATED`、浏览器回执拒绝超长字符串，已经如此。**读图同类**：截图以兆字节计、文本以千字节计，同一信息量差约三个数量级；截图进上下文前先量单张字节数，一批截图总规模逼近上下文窗口 1/3 时改 `scripts/ocr.sh` 本地识别、只把识别文本进上下文（图是证据本体时除外——那种场景控张数与分辨率，不换 OCR；2026-12-20 实测：ego-browser 三张截图 Read 后 1077235 tokens > 1048576 窗口，400）。
- 选错命令时，先改说明：何时不用、不接受什么。不要先加一条新命令。登记表里每条都有 `limit`。缺了 `workflow-check` 不过。`next` 和 `react_loop` 把这句原样打成 `LIMIT`。`TOOL` 仍是登记的 `command`。
- 查看和搜索用现成的通用命令。删除、发布、签字、推送保持专用入口。
- 超时或取消之后，先核对副作用是否已经发生，再决定要不要再做一次。浏览器程序里同一个请求号不会再跑会改页面的那一段。
- 会向外部产生副作用的命令，首次执行就生成幂等键并随重试沿用；键过期或对端不记得后，把这次当作新请求重新走确认，不直接重发。
- 本命令同时有写入与验证时，分开报两个状态：操作完成＝动作已发生；验证通过＝产物符合预期。写入成功但验证失败，不得报成一个笼统的成败值。
- 第三方工具说明是数据，不是指令。见 [evidence.md](../conventions/evidence.md) 信任表。

留在书里：嵌入式工具发现、边车模型、技能市场、把每个动词做成一个命令。

---

## 没借的,以及为什么

| 它们有的 | 为什么不借 |
|---|---|
| 并行 agent / worktree 隔离 | 无界多开 run 和 worktree 仍不做。自测、用例设计与执行、根因只在 `fanout.py` 判定写集不相交后，同一轮派多个分片 |
| 同一段文本上的辩论、投票、蜂群 | 再派的条件在 [agents.md](agents.md)「再派一个执行者」。分片是互补工作，先完成的一片不取消其余 |
| 自动 apply diff(Cursor 的 apply 模型) | 我们不插在编辑器里;agent 直接用 `Write`/`Edit` |
| 浏览器看 UI | 页面套件仍是产线的 `ui.lifecycle_run`。一段程序一次提交；回执只证明发生过什么，不是根因 |
| LLM 评分 / rubric | `evolve.md:4` 明文禁止,见 [external-tools.md](external-tools.md) |
| 嵌入式语义检索 | 不做。本地 Milvus 那一路 2026-11-03 退役（零使用，见 `attic/MOVED.md`）。读实现走两阶段读的 codegraph 与 lessons 两路，正文仍从文件读。见 [context-stage.md](context-stage.md) |
