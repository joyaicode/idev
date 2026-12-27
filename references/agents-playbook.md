# skill 与 agent：唤起与配合的最佳实践

[agents.md](agents.md) 讲契约**是什么**，这页讲**怎么用**。职责分离的四条硬依据在那边，
这里只说操作。

---

## 一、什么时候用哪个入口

| 你想做的事 | 怎么起 | 为什么 |
|---|---|---|
| 一张票的端到端交付 | `/idev`，说清诉求 | 导体认票 → 认场景 → 自己决定派给谁 |
| 命中某条配方（跑自测 / 提测包 / 代码审查…） | `/idev` + **说出配方别名** | S8 按原话子串命中 `workflows/<id>`，比你自己挑 agent 准 |
| 只想要某一个专职能力 | `@agent-idev-coder`（Claude Code）/ `/idev-coder`（Cursor） | 跳过路由，直接点执行者 |
| 不确定该走哪条 | `/idev`，直接描述现象 | 决策树会定场景；说不清它会先看 `deliver.yaml` 的 `stage` |

**默认走 `/idev`。** 直接点 agent 是快捷方式，代价是**绕过了认票与路由** —— 它不知道票在
哪个 stage、不知道基线密封了没有，也不会有人替你把签字点守住。

**自动唤起不需要配置。** 两边都按 `description` 匹配，触发词写在 frontmatter 里。你只要
说「这个票要提测」这类话，skill 自己会上来。

---

## 二、导体的一轮长什么样

```
认票 ──→ 认场景 ──→ [S8: workflow.py next] ──→ 读 DELEGATE 行
                                                     │
                            ┌────────────────────────┴───────────┐
                            │                                    │
                     DELEGATE none                        DELEGATE <agent>
                            │                                    │
                     你自己做这一步                        组委派包 → 派出去
                     （human.gate 永远在这边）                     │
                            │                              收回报、核证据
                            └──────────────┬─────────────────────┘
                                           ↓
                              落委派留痕 → record → 一轮一条 trace
```

五个动作，每一个都有不能省的理由：

1. **`next`** —— 别凭记忆猜下一步是谁。配方改过 step 的话，你记的是旧的
2. **读 `DELEGATE`** —— `none` 和 `<agent>` 走两条完全不同的路
3. **组委派包** —— agent 看不到对话历史，这是它唯一的输入
4. **核回报** —— `PASS` 而无证据路径不作数，打回重做
5. **落留痕 + record** —— 留痕是出问题时唯一能回看的东西

派 agent 之前 `python3 scripts/console.py live --add --feature <f> --step <step> --agent <agent>`，`record` 之后 `live --clear`。人在中控台里说的话，包括点件数之后写下的调整意见，下一轮 `pending` 读到就当作原话，`reply --text` 写回。控制台不派工、不签字。agent 与导体之间仍只有委派包、回报、留痕。

---

## 三、委派包：少一项就白跑一趟

subagent 没有对话历史。**委派包不是摘要，是它的全部世界。**

照 [agents.md](agents.md) 的固定格式抄。几个最常漏的：

| 漏了什么 | 后果 |
|---|---|
| `票目录` | 它不知道往哪写，只能 `BLOCKED(brief)` |
| `stage` | `idev-deliver` 会拒绝推进——它不许自己从 `deliver.yaml` 推断 |
| `idev_root` | coder / verifier / ops 跑不了提效脚本，路径是空的 |
| `必读` 落点页 | 它会按自己的理解干，而不是按那一页的规矩 |
| `attempt > 1` 时的 `prior_failure` | 它会重犯上次的错，这一轮白跑 |
| 配方要 `product` 时没点名 | 内核规则：不点名就不启动、不猜 |

**重派时不要凭记忆重组委派包：**

```bash
python3 scripts/delegation.py replay --feature <f> --step <step>
```

它把上次那份原样打印出来（含 `prior_failure`），**但不自动重派** —— 派不派仍是你的决定。

---

## 四、验收回报：三件事必看

1. **`STATUS` 的分类** —— `BLOCKED(brief)` 是**你的锅**（补委派包重派）、`BLOCKED(env)` 是
   产线的锅（修 `.idev/`）、`BLOCKED(logic)` 要问人。不看分类就会去改错的东西
2. **`EVIDENCE` 的路径真的存在** —— `delegation.py` 的 `evidence-present` 会查，但你自己
   也该看一眼。**没有证据路径的 `PASS` 不作数**
3. **`FACTS` 有第一手来源** —— 只写「文档」不算。文档会过时，这是
   [boost.md](boost.md) 第零节的全部要点

另外三行值得扫一眼：`DOC_DRIFT` 非「无」时派一次 `docs.backfill` 去修那页文档；
`SUGGEST` 攒够两次再走提案，不要一次就改定义；`GUIDE` 非「无」时原样抄进下一角色委派包的 `领域约束:`。
`delegation.py write` 若打出 `HANDOFF`、`CONSULT` 或 `REBRIEF`，照那一行做。`CONSULT` 不问人。

---

## 五、常见搭配

| 场景 | 典型链路 |
|---|---|
| 代码审查 | `/idev` 说「审查当前仓」→ S8 `code-review` → reviewer 出报告 → 不签收，改全部 `I*` → verifier 跑用例 |
| 小改 | `/idev` 说「走轻量」→ S8 `lite-change` → coder 改 + 自测 → 计划无信号自动过 → 检查通过就写实现审核并进入提测 |
| 线上现象 | `/idev` 说现象 → S6 → ops 分类（`kind`）→ 交 verifier 跑 `debug` → ops 定根因 → 回退或修 |
| 查一个说不清的问题 | `/idev` → S4 → ops 走 `evidence.md` 闭环 + 假设台账，**先拿事实再推理** |
| 契约 / 经验回填 | `/idev` 说「回填」→ S5 → deliver 按 setup-agents-docs 的目录落盘 |

注意每条链路里**人签字的位置**：它永远在导体这边，不在 agent 里。

---

## 六、不要这样用

| 不要 | 为什么 |
|---|---|
| 没有 `PARALLEL`、也没有 `fanout.py` 的 `FANOUT`，就同一轮派两个 agent | 写集没订死。`next` 打出 `PARALLEL` 时，先 `workflow.py delegate --open`，再把这一波的每个 `DELEGATE` 都派出去。`drive` 已经打出这一波每个 `BRIEF` 时按 `BRIEF` 派，不要再 `delegate --open`。`FANOUT_ASSESS` 先跑 assess：`SERIAL` 仍是一个 agent；`FANOUT` 的每一片写集已经订死，同一条消息派完，并且 `delegate <step> --shard <id>` 给每片一张只锁该片路径的验证租约。`drive` 已经打出每片 `BRIEF` 时按打出的结果派，回报用 `land <step> --shard <id>`，不要再跑一遍。`MERGE` 且没有 `SHARD` 时 merge 已经跑过，不要再派执行者，只 `record` 一次。`land` 打出 `SEND BACK` 时，带 `prior_failure` 的重派包已经在同一段输出里，直接派。`ASK slot` 仍原样打出。手跑 `next` 而没有 drive 时，仍先跑那条 `fanout.py assess`：`SERIAL` 再 `step`，`FANOUT` 再 `step <step> --shard <id>`，`MERGE` 再跑 merge。内核脚本的 `PREP` 已经跑完，日志在 `扫描:`。其它 `PREP` 仍先跑。人闸和产品代码写租约不在这一波里 |
| 让 agent 去问人 | 它问不到。要停问就 `BLOCKED` 回报，由导体停 |
| 跳过 `next` 直接派你觉得对的 agent | 配方改过 step 你就派错了；而且 trace 里对不上账 |
| 替 agent 写 `FACTS` / `EVIDENCE` | 那是它的交代。你代写就等于没有交代 |
| 回报 `PASS` 但没证据路径仍 `record` | `evidence-present` 会抓，而且下次复盘时你查不到任何东西 |
| 为了让检查过而放宽检查 | 见 [failure-modes.md](failure-modes.md)——这一层的 bug 几乎全是「检查在该报警时沉默」 |
| 聊天里用 `claude -p` / `agent -p` 做存活探测，或连续 8 个回合只有工具没有正文 | 回合堵住，人看不见。预算在 [SKILL.md](../SKILL.md)「回合预算」。存活是一行回复；`healthcheck` 与 `agent-smoke` 放后台 |

---

## 七、出问题时按这个顺序查

```bash
python3 scripts/delegation.py timeline --feature <f>   # 1 全链路：谁做的、多久、结果、证据
python3 scripts/delegation.py check    --feature <f>   # 2 五项诚实性检查 + §0 + 事实来源
python3 scripts/delegation.py replay   --feature <f> --step <s>   # 3 上次派的到底是什么
python3 scripts/agent-metrics.py --repo <仓>           # 4 跨票：哪个 agent / kind 问题密度最高
```

Codex 宿主多一步前置:**派不出去先查宿主,不要先改委派包。**

```bash
python3 scripts/codex-multi-agent-config.py --check   # V2 与并发槽位在不在
bash scripts/link-codex-agents.sh --check             # 五个角色与 /idev 可见性
python3 scripts/codex-multi-agent-config.py --smoke   # 一次真实调用：协作工具是否到达模型
```

两处都绿而 `spawn_agent` 仍不出现时,才按 [codex-host.md](codex-host.md) 的退化路径把 BRIEF 原文交给子会话。
看到并发偏小但检查通过,看它打出的 `NOTE`:低于一轮 4 片会排队,不是失败。

**第 2 步的责任方归因直接告诉你改哪里**：`brief-complete` 失败 → 改委派包（一处改动影响
全部 agent）；其余四项失败 → 改那个 agent。`agent-metrics` 的「下一刀」一栏按改动面从小到
大排好了。

改之前先扫 [failure-modes.md](failure-modes.md)。
