# joyspace WN0ccX7uTBpmeiFYR2TS 研读：容器 ID 版本生成与更新规则

> 源：https://joyspace.jd.com/pages/WN0ccX7uTBpmeiFYR2TS（陈云，2026-12-19，线上问题《Broker 启动成功约 30 秒后反复异常退出（A/B 交替死循环）根因分析》）。经 ego-browser 借本地登录态读取；正文 6755 字 + 三块虚拟化表格/流程图（逐项对照 1383 字、状态机闭环 1017 字、证伪结论 641 字）+ docker events 证据表 + 预案脚本，全部以文本取得，零截图。

本文档不是 k8s 教程，是一份**根因分析**；「容器 ID 版本生成和更新规则」这个问题的答案，
是文中「原生 kubelet 的正确性依赖一条底层不变量，而 JDOS 魔改打破了它」的主线本身。

## 一、原生 Kubernetes 的规则（文档认定的不变量）

**容器每次重启 = 重新 CreateContainer + StartContainer = 全新 containerID（newCID != oldCID），RestartCount 递增。**

containerID 不只是运行时句柄，它是 kubelet 一组内存态的**主键**。重启换代时四组部件都围绕「ID 变了」工作：

| 部件 | 换代时做什么 | 为什么依赖 ID 唯一 |
|---|---|---|
| `prober/worker.go` | `if w.containerID != c.ContainerID` 命中 → `livenessManager.Remove(oldCID)`、重置 initialValue、onHold=false | 换代检测**就是**比 ID |
| `livenessManager / readinessManager`（resultsManager） | 以 cid 为 key 存 Success/Failure | 旧 ID 永不再运行，对它写 Failure 无害 |
| `GenericPLEG` | relist 周期（实测 1.01155s = 1.000s + 11.55ms relist 耗时）对比前后两次容器列表；kill 旧 + start 新涉及 oldCID/newCID 两个 ID，**必产出事件**，statusManager 必刷新 StartedAt | 同 ID 同 Running 态 → 前后两拍无差异 → 0 事件 |
| `doBackOff` | 依据独立的 Exited 旧容器记录计算退避（10/20/40/80/160/300s 封顶） | Running 态被同 SyncPod 杀起的路径没有 Exited 记录 |
| `SyncPod` | 新容器启动后用 newCID 查 `livenessManager.Get(newCID)` → 未命中或 Success → 放行 | 用旧 ID 查会查到**上一轮的**结论 |

**规则总结**：原生语义下「容器版本」=（containerID, StartedAt, RestartCount）三者一致地换代；任何一环看到 ID 不一致就触发清理/重置。

## 二、JDOS 魔改 kubelet 的规则（故障源）

**原地重启复用同一 containerID**：定制 `SyncPodResource`（kubelet.go:1557）走原地 `docker start`，无 CreateContainer——CreatedAt 停留在 2026-09-01、RestartCount 恒 0、containerID 全程 `docker://6784759dc508...` 不变。**但四组部件没有同步改造**，仍在按「ID 会换」的原生假设工作。逐项对照（文档原表）：

| 环节 | 原生 | 魔改 | 直接后果 |
|---|---|---|---|
| 重启方式 | 新 containerID + RestartCount 递增 | 原地 start 同 ID，RestartCount 恒 0 | 以 ID 为主键的内存态跨重启串台 |
| worker 非运行态处理 | 对 oldCID 写 Failure（旧 ID 不再运行，安全） | 保留原生逻辑，对复用的同一 cid 写 Failure | 容器还没重启就给下一轮判了死刑 |
| 换代检测 | ID 不等即命中清理 | ID 从不变，分支永不命中 | livenessManager[cid] 不被清理/重置 |
| SyncPod 存活评估 | Get(newCID) 未命中/Success | 同 cid 查到上一轮退避期的 Failure | 启动 0.15s 即 KillContainer(30s) |
| GenericPLEG | oldCID/newCID 两个 ID 必出事件 | 78.3ms 间隔（< 1.012s 周期）同 ID Running→Running，0 事件 | statusManager 保留旧 StartedAt，B 轮 0.87s 即被探测（跳过 initialDelaySeconds=15） |
| doBackOff | 有 Exited 记录可算退避 | Running 态杀起无 Exited，返回 false | A 轮死后永远 0 退避，78ms 拉起 B 撞 ZK 冲突 |

## 三、四环耦合死循环（规则被打破后的动力学）

1. B 类退出（ZK session 冲突，exitCode=1）进 CrashLoopBackOff → State.Running == nil → 下一拍 liveness worker（实测锁相 :x1.078）把 livenessManager[cid] 染成 **Failure**（染毒）
2. 5 分钟退避到期（.251，syncTicker）→ 原地 start 同 ID → A 轮启动，livenessManager 仍是 Failure
3. A 轮启动 0.15~1.0s 首个 PLEG relist 上报 ContainerStarted → SyncPod 读到 Failure → `docker stop -t 30`（SIGTERM）；PID 1 此刻是 bash（kafka_run.sh 在 exec tini 之前），内核静默丢弃 SIGTERM
4. Kafka 照常启动、过 readiness（21:03:20.542, Ready=True）和 liveness（21:03:21.078，**洗白回 Success**）——但在途的 docker stop 撤不回；SIGTERM 后精确 **30.008s** SIGKILL（exitCode=137，ZK session 未关）
5. 同一 SyncPod **78.3ms** 后原地拉起 B；PLEG 漏检（间隔 < 周期、ID 未变、Running→Running）；B 撞上 A 的 18s ZK session（12.28s 时 exitCode=1 自退）→ 回到 1，**永动**

关键时序证据（docker events 纳秒实录）：`+0.000 start` → `+0.153 kill signal:15` → `+21.2s ready` → `+21.75s liveness pass` → `+30.161 kill signal:9`（距 signal:15 精确 30.008s = terminationGracePeriodSeconds:30）→ `+30.266 die 137` → `+30.344 start B`（无 create/destroy）→ B 后 +0.87s readiness 即被探测（< 15s 延迟，实锤 PLEG 漏检）。

## 四、文档的工程结论（与本仓规约的对照）

- **根治**（平台侧）：原地 StartContainer 复用旧 ID 前必须 `livenessManager.Remove(containerID)`（含 readinessManager/worker 重置）；换代识别键从 containerID 改为 (containerID, StartedAt) 复合标识或显式代次，GenericPLEG/statusManager 在原地 kill+start 时刷新 StartedAt
- **Kafka 侧 100% 规避**：去掉 broker 的 livenessProbe（只留 readiness + 外部告警）——没有 liveness worker 就没有 Failure 写入，从源头消除误杀触发器；该 liveness 脚本本就只能查「9091 端口是否 LISTEN」，对 JVM 假死/长 GC 检出力极弱
- **无效改动**（避坑）：把 tini 提前/让 bash 捕获 SIGTERM **不能**解决——A 轮若 0.15s 即退，连洗白 livenessManager 的机会都没有
- 与本仓 `conventions/evidence.md`「锁定故障源 ≠ 查明根因」同构：文档把问题 1（首次死亡诱因）明确留为待取证（dmesg/messages/dockerd 02:45~02:48），不拿推测冒充定论；四候选假设全部以反证证伪（实时 liveness 失败 / spec hash 变更 / OOM/外部 kill / Operator 滚动）
- 原地破局「终极石锤」：A 轮 liveness 通过后（t≈16~22s，PID 1 已是 tini、livenessManager 已洗白）补发 `docker kill -s TERM <cid>`——优雅停机 → closeSession → 78ms 原地拉起 B → 不再撞 ZK → 循环终结；预案脚本在容器内等 t∈[16,24) 且 ready 文件在、zk-connected 不在、PID1=tini、java 监听 9091 时向 java 进程发 TERM

## 五、回答本题：容器 ID 版本生成和更新规则

- **生成**：原生 k8s 里 containerID 由容器运行时在 **CreateContainer 时生成**，一次重启一次 Create 就一个新 ID；这是 kubelet 探针缓存、换代检测、退避、状态上报四组逻辑共享的主键
- **更新**：原生规则下 ID 的「版本更新」隐含在每次 CreateContainer 里（老 ID 随 Exited 记录退役）；**不存在「同 ID 重新开始」这一状态迁移**——所有部件的正确性都以它为前提
- JDOS 魔改引入了原生没有的状态迁移（同 ID 原地重启），却没有给四组依赖 ID 唯一性的部件做适配——这就是 325 轮死循环的全部机理
