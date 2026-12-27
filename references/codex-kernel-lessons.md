# 从 Codex 内核借来的四件事（以及不借的部分）

> Go/Python 成对双实现（signoff、run.yaml、delegation 留痕等）的现状与退场条件一览，见 [go-python-pairs.md](go-python-pairs.md)。

来源：`openai/codex` 源码（`codex-rs/core`，HEAD `4c7187e`）+ 本机
`codex-cli 0.177.4`。只提炼能变成 idev 既有账本上一条可机检规则的部分；
不做第二套 agent 运行时。

## 一、指令装配有固定层级与预算

Codex 的顺序（`codex-rs/core/src/agents_md.rs`、`context/base_instructions.rs`、
`context/developer_instructions.rs`）：

1. 模型基础指令
2. 开发者指令
3. 项目 `AGENTS.md`：从项目根逐层到 cwd，`AGENTS.override.md` 覆盖同名层
4. 用户 / 线程指令
5. 环境上下文

项目文档有硬预算 `project_doc_max_bytes`，超了告警且不静默截断整份；线程指令
另有 10k token 上限，超了直接拒绝而不是截断。

**idev 的对应：** `SKILL.md` 是唯一入口，`references/agent-brief.md` 是 1 分钟冷启动；
阶段正文按 `session-context` 的 `OPEN` 懒加载。这条已经成立，不新增第五种指令文件。

## 二、压缩是「装配事实」，不是「让模型自由总结」

Codex 的 `ContextManager`（`context_manager/history.rs`）在压缩后替换模型窗口，
但保留三类东西：host-owned facts、跨窗口保留项、以及一份可回放的检查点。
压缩前后各有 `PreCompact` / `PostCompact` hook（`compact.rs`）。

**idev 的对应：** `scripts/context-budget.py`。

- `assemble` 从既有 YAML / `review.md` 复制事实：`baseline_revision`、`goal`、
  `stage`、`open_steps`、`prior_failures`、`open_findings`、`unproven_cases`，
  写到 `<票>/workflow/checkpoint.yaml`。
- `audit` 只比较「源里现在有、检查点丢了或过期」；源不存在不算漂移——
  early-stage 票没有 `plan.yaml` 是正常的。
- 它不生成任何摘要句，也不当门禁：只有显式运行才跑，失败只报哪一项漂了。

这补上了 `resume.yaml` 的缺口：resume 是指针包，checkpoint 是「新窗口必须带着走的事实」。

### 2a. 阶段切换也触发装配

Codex 的压缩只发生在窗口边界；idev 的窗口边界不止 token 阈值一个。阶段完成即
`STAGE_HANDOFF`（`deliver/SKILL.md` 4a），下一阶段按约定在新会话里继续——那正是一次
新窗口。所以 `trace.py` 在打出 `STAGE_HANDOFF` 时调用同一个 `checkpoint_line`，
把基线、阶段、open 步、未决 finding 先装配好。小于 `CONTEXT_FULL` 的阶段跳转也覆盖到。

这不是新停点：装配失败只丢一行 `CHECKPOINT`，不挡这一轮。

### 2b. 新会话先看环境

Codex 每轮注入 `<environment_context>`（cwd、分支、沙箱），模型因此不会把脏工作区
当成干净基线。idev 的等价物是 `session-context.py` 的 `ENV repo=… branch=… dirty=N`
（shallow 克隆另打 `ENV_SHALLOW`）。它只读 `git status --porcelain`，不改任何东西；
不是 git 仓就沉默。理由与 `references/agent-common.md` 的「脏工作区不要回滚别人的改动」同源：
先知道脏，才谈得上不动它。

## 三、工具输出先截断再进上下文

Codex 的 `format_exec_output_for_model`（`tools/mod.rs`）统一附上退出码、耗时、
总行数，并按 `TruncationPolicy` 截断；工具调用走 `ToolRouter` + `ToolCallRuntime`，
有并行执行与审批上下文（`tools/parallel.rs`、`tools/approvals.rs`）。

**idev 的对应：** `references/agent-common.md`「发工具的方式」已经要求大文件按区间读、
搜索带 `-m` / `head`；`context-stage.py` 的 80 行/4000 字符上限是同一思路。
不新做工具路由器——五执行者本来就跑在宿主工具上。

## 四、子 Agent 是受控注册表，不是随手再派

Codex 的 `multi_agent_v1`（`tools/handlers/multi_agents_spec.rs`）默认让子 Agent
继承父模型，只在显式要求时覆盖；`agent/registry.rs` 记线程树、限深度、限并发；
`agent/role.rs` 的角色覆盖只能**收窄**能力，不能替换父会话的权威。

**idev 的对应：** `references/agents.md` 已经有五执行者与「再派一个执行者」的判据，
`kind_agents.py` 是 kind→agent 登记表。2026-12 起宿主侧也接上了 `spawn_agent`：五个角色
经 `link-codex-agents.sh` 落到 `~/.codex/agents/`，`codex-multi-agent-config.py` 同时打开
V2 并把并发设成 9 槽（导体 + `fanout.py` 的 8 片上限）。两条稳定性边界没有变：
**执行者仍不派执行者**（再派判据只在导体；V2 也忽略 `agents.max_depth`），
**并发到顶是 `QUEUED` 而不是第二个 run**。宿主是否暴露该工具仍取决于模型/网关，
退化路径见 `references/codex-host.md`。

## 不借的部分

- **不做第二套对话运行时。** idev 的导体在主会话、执行者在宿主 subagent，这个分工
  是签字权与人机共驾的前提（`references/agents.md` 四条硬依据）。照搬 Codex 的
  session/thread 管理会把签字权挪进一个执行者。
- **不做自动压缩触发。** `trace.py` 的 `CONTEXT_FULL` 只提醒；压缩检查点由人/导体
  显式 `assemble`。自动改写上下文与「不用分数当门禁」同一条线：改了什么必须可追。
- **不引入 token 计分。** checkpoint 记录事实有无与是否过期，不记录「压缩得多好」。

## 一句话

借的是**事实装配与漂移机检**，不是**运行时**。前者能挂在 idev 现有账本上，
后者会把导体降级成执行者。
