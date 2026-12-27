# Codex 宿主（安装、核对与排障）

从 [agents.md](agents.md)「委派契约」拆出的宿主专节：五个执行者对 Codex 的生成链、
多子 Agent 运行时的安装与核对、已知限制与排障顺序。委派契约本体仍以 agents.md 为准。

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
