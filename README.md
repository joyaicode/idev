# idev

人机共驾的 AI 端到端交付生命周期导体 —— **一个 skill 当导体，五个 agent 当执行者**。

真源是这个 git checkout；`~/.cursor/skills/idev` 是指向它的 symlink，别名
`~/.claude/skills/idev`、`~/.agents/skills/idev`、`~/.joycode/skills/idev` 再指向那里。只有一份内容。

## skill 与 agent：为什么要两种机制

| | **skill**（`/idev`） | **agent**（`/idev-coder` 等五个） |
|---|---|---|
| 身份 | 导体，注入主会话 | 执行者，独立上下文 |
| 做 | 认票 · 路由 · 组委派包 · 验收回报 · 记账 | 在落点页里干活 · 产出工件 · 给证据 |
| 独占 | **签字权** · 与人交互 · 写 trace | 上下文隔离 |
| 不能 | 亲自执行已委派的 step | 签字 · 问人 · 写 trace |

**不是选择，是约束：** `scripts/lib/workflow_spec.py` 的 `is_human()` 按词表拒绝 agent / 模型 / 角色名，存在
`config/people.yaml` 时还须在白名单里——**agent 名字签字在代码层就被拒**；subagent 看不到对话历史，
无法与人往复确认；Cursor 的「subagent 启动的 subagent 不能再启动」也要求导体在主会话。
把导体也做成 agent，等于把「人机共驾」降级成「无人值守」。

两者之间只有三样接口：**委派包**（skill→agent）、**回报**（agent→skill）、
**留痕**（双向存原文，可重放）。再派一个执行者，只为上一手生成时拿不到的信息。职责分离全文见 [references/agents.md](references/agents.md)。

## 目录

| 路径 | 作用 |
|------|------|
| `SKILL.md` | 唯一入口：导体 · 场景路由 S1–S8 · skill↔agent 分工 · 提效三板斧 |
| `agents/` | 五个执行者：deliver（需求/架构/文档）· coder（编码/构建/提交）· reviewer（审查）· verifier（红绿/环境）· ops（排障/论证） |
| `workflows/` | 内核编排配方（任何产线都能用） |
| `deliver/` `verify/` `ops/` `docs/` `conventions/` | 阶段模块与规约 |
| `scripts/workflow.py` | 按配方驱动 `run.yaml`，`next` 打印 `OPEN` 落点页 + `DELEGATE` 派给谁 |
| `scripts/lib/kind_agents.py` | `kind → agent` 登记表（29 kinds / 5 agents，24 委派 / 5 导体保留） |
| `references/feedback-loop.md` | 双向反馈环：下游质疑上游 · 订正后全线对准 · 交付后跟进 |
| `scripts/lessons.py` | 经验台账：六问必答 · 决策步可附 prefix · 候选→人确认+复现→权威 · 召回只给建议 |
| `scripts/sediment.py` | 程序候选：两条不同结果+人确认才留下。事实仍走经验账。不执行脚本 |
| `scripts/context-budget.py` | 压缩前检查点：从既有 YAML/review 装配事实，审计哪一项丢了或过期（不是摘要，不是门禁） |
| `scripts/context-stage.py` | 两阶段读：薄目录再加载一个区间。两路来源 codegraph 与 lessons |
| `references/codex-kernel-lessons.md` | Codex 内核四件事的提炼与边界（指令层级 · 压缩检查点 · 输出截断 · 子 Agent 收窄） |
| `references/rootcause-guards.md` | 根因十条强约束：来源/时间窗/穿透/双证据/快照/排除举证/插桩登记/收尾清零/证据充分性/台账外不许立论 |
| `scripts/artifact-match.py` | 运维:产物与源码是否同源（MATCH/AHEAD/UNKNOWN） |
| `scripts/suspect-changes.py` | 运维:变更窗归因——时间窗 × 变更记录（× 产物差异交集）→ 嫌疑清单，只提名不立案 |
| `scripts/instrument.py` | 运维:插桩台账——有界运行时取证，登记/双向对账/收尾清零 |
| `scripts/review-findings.py` | 审查:review.md 的 I* 四态机检与统计（锚点/驳回理由/复现） |
| `scripts/review-lessons.py` | 审查:已解决 finding → lessons 候选（六问齐才落，人 promote 才权威） |
| `scripts/ub_quality.py` | 质量:UncleBob 门 advisory——固定起点/函数清单/不恶化基线/结构重复（外接 crapper/dryer，$UB_MODE_HOME） |
| `scripts/realign.py` | 需求订正后查七类漂移，给出向前的重做顺序 |
| `scripts/ui-evolve.py` | 编写阶段查剧本状态冲突，提 branch / reorder 方案（不改文件） |
| `scripts/ui-playbook.py` | UI 剧本生命周期：create→read→change→restore→cleanup，实体打标 |
| `scripts/req-ground.py` | 密封前把需求落到既有代码：落点/影响面/冲突/边界/方向 + 竞品对比 |
| `scripts/ui-spec.py` | 需求细到交互层：校验 `ui` 规则，生成 json-render spec + 零依赖预览 |
| `scripts/stage-gate.py` | 七视角把关：experts.md 拒过清单里可机检的那一半（`--list`） |
| `scripts/delegation.py` | 委派留痕：write / check / replay / timeline / eval |
| `scripts/agent-metrics.py` · `agent-review.sh` | 跨票指标 · 定期复盘（只起草不 land） |
| `scripts/failure_signature.py` · `hypothesis.py` · `turn-budget.py` | 提效：失败签名归一化 · 假设台账 · 回合预算（无正文回合 + 串行只读比率；零参数读本会话转录） |
| `references/agents.md` · `agents-playbook.md` | 委派契约（是什么）· 唤起与配合最佳实践（怎么用） |
| `references/boost.md` | 提效：**本地事实优先**（文档会过时）· §0 交代 · 签名归一化 · 假设台账 |
| `references/code-agent.md` · `scripts/repl.py` | 用代码表达推理：计算的源码与输出落成证据 |
| `references/agent-accuracy.md` | 准确率护栏：借 Cursor/Claude Code 的机械约束（6 条机检） |
| `references/external-tools.md` | Langfuse 导出 · promptfoo 回归断言 · skill-up 规则断言 · 为什么不装 DSPy |
| `references/tool-calls.yaml` | 外部工具场景调度表：何时唤起（kind/stage/票面目标 + PATH 探测 → 委派包「可用工具:」行） |
| `promptfoo-gen.py` · `skill-up-eval.py` | 格式断言（0 评分）· 内核变动后跑 skill-up |
| `evals/` | skill-up 套件。只含 `must_contain` / `must_not_contain` |
| `references/agents-evolve.md` · `failure-modes.md` · `agents-todo.md` | 可调试与自进化 · 失败模式清单 · 待办 |
| `state/` | 仅导体自身会话的中间产物；产品会话写到该仓 `.idev/` |

产线流水线不写进本仓。当前试点产线配方在：

`~/go/src/coding.jd.com/joypaas/.idev/workflows/`

其它产品仓只留 `marker.yaml` + `extension_root: ../joypaas`（或等价相对路径）。

## 第一方 agent CLI（ideva）

ideva 是把导体装进自己的二进制：模型经 OpenAI 兼容层接入（ollama / JDCloud / 本地 JCP 同一路径），SKILL.md 组装为系统提示词，五执行者以子 agent 委派（frontmatter 工具白名单宿主级强制），控制面 16 工具经 MCP 客户端挂载，idevd 另有 `mcp-http` HTTP 传输；ideva 自身也暴露 MCP server（executors/delegate 两工具），A2A Agent Card 与 LSP 客户端为协议骨架。人签通道不变：`gate approve` 永不出现在任何 agent 面上。

```bash
go build -o bin/ideva ./cmd/ideva && go build -o bin/idevd ./cmd/idevd
IDEVA_MODEL=qwen2.5:14b bin/ideva                  # REPL（本机 ollama）
bin/ideva -preset jcp -model GLM-5.3               # 本机 JCP 代理（127.0.0.1:11435，占位 key）
IDEVA_MODEL=<model> IDEVA_BASE_URL=<网关> bin/ideva -p "一次性问题"
idevd mcp-http 127.0.0.1:7788                       # 控制面 HTTP MCP
```

`-preset`（或 `IDEVA_PRESET`）填 `ollama` / `jdcloud` / `jcp` 三选；preset 是默认不是锁——显式 `-base-url`/`-api-key` 恒覆盖之。

**多通道配置与 REPL 内切换**：`~/.idev/channels.yaml`（`-channels` / `IDEVA_CHANNELS` 可改路径）可配多个提供方，每个带自己的模型清单；不带 provider 旗标启动时按文件里的 `default` 通道起会话。REPL 内 `/channels` 列通道、`/models` 列当前通道模型、`/use <通道>` 切提供方、`/model <名>` 切模型——历史不丢，同一对话继续。文件里列了 `models` 的通道会拒绝清单外的模型名（拼错在 `/use` 时报，不是三次回合后网关 404）；没列清单的通道接受任意名。

```yaml
# ~/.idev/channels.yaml 示例
default: jcp
default_model: GLM-5.3      # 只作用于 default 通道；其余通道取自己 models 的第一个
providers:
  jcp:
    preset: jcp             # 继承 preset 的 base_url/key，可再被本块 base_url/api_key 覆盖
    models: [GLM-5.3, DeepSeek-V4.1-Flash, Kimi-K3.1]
  ollama-local:
    preset: ollama
    models: [qwen2.5:14b, qwen3:8b]
  work:
    base_url: https://<网关>/v1
    api_key_env: WORK_KEY   # 从环境变量读 key，真密钥不进文件
    models: [m-a, m-b]
    timeout_s: 60           # 可选：单请求超时（默认 120s）
    extra_headers: {X-Org: acme}
decision:                   # 可选：判断模型边车（不写 = 不启用）
  mode: jcp                # jcp（本地代理，推荐）| ollama | typesafe | off
  model: GLM-5.3-jcloud    # jcp 模型名见 `jcp model list`；ollama 用 tag
  timeout_s: 45            # jcp 是思考模型，一次采样要留足；5 票并发跑，墙钟≈最慢一票
  votes: 5                 # jcp 专用：并发计票采样数（默认 5，上限 9）
  gate:                     # 阈值从 evals/decision/ 校准车道出，不照抄官方值
    tool_gate_conf: 0.80    # 工具门禁：exceeds 判定的 confidence 下限
    fanout_conf: 0.50       # fanout 第二意见：串行回落的 confidence 下限
    report_conf: 0.50       # 回报内容检查：suspect 的 confidence 下限
```

显式旗标/env 恒优先于文件（旗标模式下 `/use` 不可用、`/model` 接受任意名）；文件存在但解析失败是启动错误，不是静默回退。

**decision 边车**（配置一次、启动时读一次、不跟随 `/use`）：判断模型只做 prefill 式判定（choice/score/noul + 概率分布），三个挂点——非只读工具调用的灰区门禁（拒绝 = 该调用的 ERROR 工具结果，模型可改口）、fanout assess 的并行第二意见（只踩刹车不加油门）、委派回报的内容对题检查（suspect 只 WARN 不拒收）。任何故障（无配置/超时/端点错）一律放行；确定性 Deny 红线仍在它下面独立生效。provider 三选：`jcp` 本地代理（思考模型，5 票计票当分布，2026-12-19 校准 8 例 accuracy 0.875）、`ollama`（单 token logprobs 读分布）、`typesafe`（真协议）。本地 confidence 均**未校准**——阈值必须由 `evals/decision/`（`scripts/test_decision_calibration.py`）的可靠性曲线背书。

会话转录落 `~/.idev/agent.db`（sessions/messages 表，append-only）。架构与边界全文见 `state/proposals/20261118-ideva-main-agent.md`。

## 一键安装

```bash
bash scripts/idev-init.sh              # 全新机器引导：clone 指引（--repo/--dest）+ 依赖自动装配 + 构建 bin/idev + 同伴技能装配 + 一键安装
bash scripts/install-idev.sh            # 依赖自动装配 + skill 别名 + agents + companion skills + 客户端 hooks + codegraph git hooks + knowledge 索引重建，尾部自动 verify
bash scripts/install-idev.sh --verify   # 只核对（含外部依赖检测报告、五 agent 双宿主挂载、内核落伍提示），不改动
bash scripts/idev-update.sh            # 升级：fetch + ff-only pull + 重建 bin/idev + 幂等重装 + LaunchAgent heal + 更新摘要
bash scripts/install-idev.sh --unlink     # 各 installer 自己的卸载路径
```

编排层只调用既有的 installer，不含第二份安装逻辑；每步幂等，失败即停。
外部依赖由 `scripts/install-deps.sh` 一处负责（一数一主）：**有安全通道的自动装配**——
python 包进 user site（`pip install --user -r requirements.txt`，PEP 668 加
`--break-system-packages`）、Go 走 brew（userland）、codegraph CLI 用官方
self-contained 装配器（自带 node，只写 `~/.codegraph` + `~/.local/bin`）、
有上游仓的同伴技能（setup-agents-docs / show-me）clone 到
`~/.local/share/idev/deps/` 再 symlink 真源到 `~/.cursor/skills/<name>`。
**无通道的只报 MISS+指引**：python3 本体、sqlite3 FTS5（随 python 构建）、
本地手工产物 grilling（从既有机器拷真源）——不 sudo、不覆盖已存在文件、
缺依赖一律降级不拦截（python lane 照跑）。升级只动 git 内容：`state/`
本机运行数据（traces / lessons / proposals / 知识索引）不随 update 变更，
知识索引对着新真源自动重建。会话开场与 `--verify` 都会在 fetch 缓存显示
落后时提示 `KERNEL behind=N`。
知识资产（canon / coding-tables / 精读缺口）随 clone 即得；FTS5 索引
在安装时对着真源重建（过期即失效，索引不可分发）。同机多客户端
（Claude Code / Cursor / joycode）由同一真源 symlink 协同。
单独装某一层仍用对应脚本（见下）。

## 装 agent

```bash
bash scripts/link-agents.sh            # 装到 ~/.claude/agents 与 ~/.cursor/agents
bash scripts/link-agents.sh --check    # 核对两处是否齐全      # agents/*.md -> ~/.claude/agents/（Cursor 兼容读同一处）
bash scripts/link-codex-agents.sh      # 生成并装到 ~/.codex/agents，同时打开多子 Agent 模式（V2，8 路子会话）
```

`/idev` 的 skill 别名由 `bash scripts/link-idev-aliases.sh` 安装——Claude Code
只从 `~/.claude/skills` 读用户级 skill，该别名必需（2026-10-19 实测验证）；
Codex 读 `~/.agents/skills/`，同一批别名里的那一份即覆盖。三宿主字段对照与
Codex 已知限制见 [references/agents.md](references/agents.md)「Codex 宿主」。
Codex 的多子 Agent 运行时默认关闭；上面这条安装会在 `~/.codex/config.toml`
写入一个受控块（`enabled = true`，9 槽 = 导体 + 8 个子会话），与五个角色一起
核对、一起撤销。只关运行时：`python3 scripts/codex-multi-agent-config.py --unlink`。
`--check` 只核对配置与角色；要确认真能派出去，跑一次
`python3 scripts/codex-multi-agent-config.py --smoke`（会花一次模型调用）。
待办与验证状态见 [references/agents-todo.md](references/agents-todo.md)。

## 本机自检

**按顺序跑，前一道过不了后面的结论就不成立：**

```bash
cd ~/.cursor/skills/idev
bash scripts/selfcheck-all.sh        # 一个入口按序跑完下面七道，中途失败即停
# 等价的单道（selfcheck-all 内部就是这个顺序）：
bash scripts/syntax-check.sh       # 1 纯解析全部脚本，零副作用
python3 scripts/agents-check.py    # 2 agent 定义 + 回报格式 + 登记表同步
bash scripts/workflow-check.sh     # 3 配方与 run 契约
bash scripts/refs-check.sh         # 4 文档交叉引用
bash scripts/selfcheck.sh          # 5 内核锁 26 道
bash scripts/agent-smoke.sh        # 6 委派层端到端 514 条
bash scripts/healthcheck.sh        # 7 环境与拓扑
```

全部期望 `PASS`。`syntax-check` 必须第一个跑——**smoke 抓不到 smoke 自己的语法错**，
不能解析的脚本一条断言都不会执行。详见
[references/failure-modes.md](references/failure-modes.md) 第十一条。

单测与快照核对另跑，不进上面这条链（都不依赖内核拓扑）：

```bash
python3 scripts/test_signoff.py      # 签字文法与身份，165 条共享用例
python3 scripts/test_concurrency.py  # 三条写盘路径的并发不丢失
python3 scripts/test_signals.py      # SIGNAL / 决策答复规则
bash test/golden/record.sh --verify  # 53 个 golden 场景（51 + fixed 2）：CLI 输出快照（Go 迁移安全网）
python3 scripts/gen-kinds.py --check # kind 表的五份生成物是否最新
```

**两本引擎账，改 CLI 或改 `workflow.py` 时两本都要绿：**

| 车道 | 引擎 | 覆盖 |
|---|---|---|
| `test/golden/record.sh --verify`（53 个 txtar，含 `fixed/` 2 个） | 钉死 `IDEV_ENGINE=python` | Python 驱动自己的行为（含签字文法），字节级快照 |
| `scripts/selfcheck.sh` 驱动段 | 钉死 `IDEV_ENGINE=python` | run 状态机、AUTO、独立验证等语义锁 |
| `test/gate-channel.sh`（23 例）/ `test/lease-channel.sh`（25 例） | 默认 go（自建 `bin/idev` + `IDEV_BIN`/`IDEV_DATA`） | gate/lease 通道：短码、TTY、白名单、写租约与 verify 租约围栏 |
| `go test ./...` | Go 进程内 | runsvc / gatesvc / leasesvc / sqlite store、e2e 七步 |

**重录 golden 要说出理由。** 裸跑 `bash test/golden/record.sh` 把每处漂移打成 `DRIFT` 并**拒绝写入**；
确认过每一处都是你有意改的，才用 `--accept "<理由>"` 重录，理由会打在结果旁边。
把安全网拆掉而不被发现的唯一办法，就是在一处真实回归上重录一遍。

## 系统架构

架构图（交互式 HTML，含委派主回路 / gate 签收通道 / 双引擎三个聚焦视图）：[docs/idev-architecture.html](docs/idev-architecture.html)。规格真源 `state/idev-architecture.json`（archify showcase 9/9 通过）。

**架构优势：**

| 优势 | 机制 |
|------|------|
| **签字权不可旁路** | `is_human()` 词表 + people.yaml 白名单在代码层拒绝 agent 签字；A 类签字走终端短码，审批绑定内容摘要（WillWrite + subject digest），不绑定名字 |
| **上下文隔离** | 五执行者各自独立上下文，互不污染；与导体之间只有委派包 / 回报 / 留痕三样接口 |
| **留痕可重放** | 委派留痕存原文、双向可重放（`delegation.py` write/replay/timeline/eval）；审计链 `audit verify --from 1` 从创世复算，断链报出第一条坏 seq |
| **双引擎各管各账** | Python `workflow.py` 拥有 run.yaml 与配方；Go CLI 拥有 gate、lease、审计。两本引擎账都有测试锁住 |
| **单一真源** | `registry/kinds.yaml` 是 kind 表唯一真源，五份生成物由生成器同步；`internal/domain/` 零 IO（depguard 强制），`pkg/canonical` 支持离线核验 |
| **产线解耦** | 内核配方任何产线可用；产线流水线写在自己仓的 `.idev/workflows/`，产品仓只留 marker.yaml + extension_root；多客户端共享同一真源 symlink |

## Go 核心（迁移中）

设计全文在 [design/idev-refactor-design-v3.md](design/idev-refactor-design-v3.md)
（SHA-256 `7db523d4…974fcbde`）。两套引擎各管各的账：

- **Python `scripts/workflow.py` 拥有 `run.yaml`**：配方驱动、委派留痕、票 YAML
  仍是它写。`IDEV_ENGINE=python` 是回退开关（golden 与 selfcheck 驱动段钉死用它）。
- **Go CLI `cmd/idev` 拥有 gate、lease、审计**：A 类签字走终端短码
  （`idev gate request/approve`），写租约走 `idev lease acquire/release`，
  降级批准（`assurance.downgraded`）按周计数走 `idev audit downgrades`，
  审计链复算走 `idev audit verify`（`--from 1` 从创世算起，断链报出第一条坏的
  seq 并退出 1），数据落在 `~/.idev`（`IDEV_DATA`）。默认引擎是 go——`workflow.py` 的
  `record <gate> PASS` 与 `delegate` 会调 CLI（找 `bin/idev`，其次 PATH，或
  `IDEV_BIN` 直指）；没有二进制时 A 类签字报错并给出两个出路
  （`go build -o bin/idev ./cmd/idev`，或 `IDEV_ENGINE=python` 回退）。

```bash
go build -o bin/idev ./cmd/idev   # workflow.py 默认找 bin/idev
go test -race ./...               # domain 零 IO；app 与 sqlite 同测，domain 覆盖率门槛 90%
golangci-lint run ./...           # depguard 守住 domain 零 IO
python3 scripts/gen-kinds.py      # 改 registry/kinds.yaml 后重新生成五份副本
```

- `registry/kinds.yaml` 是 **kind 表的唯一真源**。加一个 kind 只改这个文件，再跑
  生成器；`selfcheck` 会检查生成物是否最新。
- `api/schemas/` 是契约真源（JSON Schema Draft 2020-12，10 份）。`recipe.schema.json`
  与 Python 的 `workflow_spec.check_recipe` 对同一批配方给出相同判断，有测试守着。
- `internal/domain/` 零 IO：状态机与策略都是纯函数。这条约束由 `.golangci.yml` 的
  depguard 规则强制，CI 里有一个探针确认它真的会拦。
- `pkg/canonical` 与 `pkg/schemas` 可被仓外 import：离线核验一份密封或一条批准记录
  不需要跑 idevd。

## 驱动一次配方（产品仓内）

```bash
W=~/.cursor/skills/idev/scripts/workflow.py
cd ~/go/src/coding.jd.com/kafka-project   # 任意带 marker 的产品仓

$W resolve localdev-start                # 经 extension_root 找到 joypaas 配方
$W start localdev-start --param product=kafka
$W next
$W record <step> PASS --evidence …
$W status
```

要票配方加 `--feature <票名>`。停问步（`human.gate`）在检查过了之后 `record PASS`。不另要确认。门还开着时，同一次记录把它批准。

## 推到 GitHub（以后）

仓库已在本目录初始化。授权后再推：

```bash
brew install gh          # 若未装
gh auth login --web --scopes repo
cd ~/.cursor/skills/idev
gh repo create idev --private --source=. --remote=origin --push
```

或把远端地址换成你账号下已有空仓：

```bash
git remote add origin git@github.com:<你的账号>/idev.git
git push -u origin main
```

## 提交点

| commit | 说明 |
|--------|------|
| `912c836` | workflow 三件套快照（语法 / 校验 / 驱动 + 14 份内核配方） |
| （本说明之后） | 补齐 `will_write` 校验说明 + 本 README |

变更细节见 [references/changelog.md](references/changelog.md)；发版摘要见 [references/releases.md](references/releases.md)。使用说明见 [references/guide.md](references/guide.md)。
