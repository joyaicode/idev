# 现象先分类（不准猜完就改）

只定 `kind` + `handoff`。分类不是根因。对不上就 `unknown`，停问。

| kind | 你看到的 | 去做 | 不要做 |
|------|----------|------|--------|
| `onboard` | 登录/接入/嵌套控制台起不来 | `handoff` 填当前产品 `.idev/handoff.yaml` 的接入 Skill | 在 idev 里另写一套 PIN / CORS |
| `runtime` | 产品集群/实例运行时事故 | `handoff` 填当前产品 `.idev/handoff.yaml` 的事故 Skill | 把 Release 健康当成运行时；自动重启 |
| `feature` | 已交付（或交付中）能力与**密封基线**不符；同一环境/产物上能指到 item | 本 Skill + verify `debug` | 口头加一条新 must |
| `patrol` | 人要重放已登记回归包 | verify `patrol`；无包拒跑 | 现编巡检用例 |
| `unknown` | 环境/产物/层说不清 | 停，要齐现场四件 | 写结论或回退 |

## 现场四件（缺一就停）

1. **现象** — 用户屏幕上的原话，不是「接口 500」。
2. **环境** — 本机 webpack / 本机 jar / 测试域名 / 生产。
3. **产物** — 哪次发布、哪份包；禁止对着源码修、让用户在旧包上验收。
4. **可观察物** — 一条请求/响应、一段日志、一个监控点。页面现象带上那次回执（请求、响应与当时的页面状态）。

**可观察物的质量线**（出处见 canon §9 与 [evidence.md](../../conventions/evidence.md) 闭环 1）：日志要能定位到层（哪个服务、哪个动作，不能定位的日志列进假设台账当线索不当证据）；告警要带行动项（人会做什么——没有行动项的告警写进 ops.yaml 备注，提醒加监控的人补）；指标要对得上时间窗（`window-source` 三选一，来源写进假设）。

现象由告警带入时，可观察物就是告警原文：`observable` 要有告警名、内容原文、时间窗，并抄进 `ops.yaml` 的 `alert` 字段；回报写 `ALERT:` 行（没告警写「无」，机检 `alert-declared`）。 appName、时间窗从告警原文解析出来，是后续日志 / 调用链 / 监控查询的参数来源——来源可追溯（`FACTS:` 点名「用户输入」），不凭经验补全。可观察物是告警**原文**（含通道标识），不是对截图的转述；多告警图样先锁定目标再分类。告警票初判走 `hypothesis.py alert-ingest`（导体），骨架自动落盘，不再手拼 ops.yaml。

## 和基线的关系

- 有密封 `baseline.yaml`：怀疑的 item 写入 `suspect_item_ids`。没有对应 item → 先问是不是 `baseline-conflict`，不要发明 item。
- 无基线（纯接入/集群）：不要伪造 `<票目录>/baseline.yaml` 来「方便排障」。
