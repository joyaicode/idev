# Go/Python 成对双实现退场表

> 姊妹篇：[../../design/idev-refactor-design-v3.md](../../design/idev-refactor-design-v3.md) §20.2（共享用例）与 P5 收尾行（退场判据）。
> 本页只回答一个问题：**每一对实现现在处于什么状态，什么时候 Python 半边可以下线。**

退场判据（P5 行原文，不新造）：**golden 一致 + 连续 2 周零回滚**，且 `IDEV_ENGINE=go`
路径下该功能无生产依赖。判据满足前，两半都必须继续通过同一份共享用例，谁也不许先改语义。

| 对 | Go 半边 | Python 半边 | 共享防漂移物 | 状态 | Python 下线条件 |
|---|---|---|---|---|---|
| signoff 判定 | `internal/domain/signoff/confirm.go` | `scripts/lib/workflow_spec.py`（is_confirm/is_human） | `test/signoff/cases.yaml`（§20.2，Go 测试与 `scripts/test_signoff.py` 同读） | 对拍在位，语义同步 | P3 人签切换后：`workflow.py` 的 gate 判定全部走 `idev gate`，`test_signoff.py` 移除 |
| ULID | `internal/domain/ulid/ulid.go` | `scripts/lib/ids.py` | 无（同格式约定） | 并行在位 | run/delegation id 的**产生方**只剩 Go 时（Python 侧只解析不生成） |
| 票目录定位 | `internal/adapters/workspace/workspace.go` LocateTicket | `scripts/lib/doc_home.py` | golden（delegation/check-feature 组） | 对拍在位 | check-feature、session-context 迁 Go（P5 明确任务）后，Python 侧只剩 `doc_home.py` 单一出口被脚本调用——**它不退**，脚本群还在用 |
| run.yaml 读写 | `internal/adapters/runyaml/runyaml.go`（CAS+flock） | `scripts/workflow.py` 572-608（flock 约定见注释） | golden（workflow record 组 53 份） | 引擎路由：`IDEV_ENGINE=go` 走 Go，`python` 走 Python | P5：`IDEV_ENGINE` 默认值翻到 go 且 2 周零回滚后，Python 写路径删 |
| delegation 留痕 | `internal/agent/delegate/trail.go`（2026-12-27 新增，MCP 通道） | `scripts/delegation.py` cmd_write | 命名与字段同名同义约定（trail.go 注释指向 delegation.py） | 双通道并存：MCP 宿主走 Go，配方路径走 Python | workflow 引擎默认 Go 后，`delegation.py write` 的调用方只剩手动补录——保留为工具，不算对 |
| 返回契约解析 | `internal/agent/delegate/delegate.go` ParseReport | `scripts/delegation.py` 128-137 正则 + `api/schemas/delegation-return.schema.json` | schema json（Python 走 lib/delegation_return.py，**Go 未读 schema**） | **漂移风险敞口**：Go 靠注释自称 mirrors | 收编任务：delegate.go 改为加载 schema json 或生成（见下） |

## 已知缺口（不退场，只登记）

1. **返回契约三处定义**（上表末行）：Python 正则、schema json、Go ParseReport 各一份。收编方向：
   `gen-kinds.py` 同款生成链——schema json 为唯一真源，Python 与 Go 的解析代码由它生成或由它校验。
   在此之前，改任何一处的字段名必须三处同改，`test/signoff/cases.yaml` 式共享用例是它缺的等价物。
2. **IDEV_ENGINE=python 的降级语义**（审查发现）：python 兜底下租约/SQLite 审计链消失、attempt 编号换来源。
   不补齐双账（那是倒退），改为**明示降级**：`workflow.py` 在 engine=python 时打出 `WARN engine=python: leases/audit unavailable`，
   run.yaml 写 `engine: python` 行，审计链断点可被 audit-traces 看见。此项落在 workflow.py，另票做。

## 本页的维护规矩

- 新增一对 Go/Python 双实现时，本表加一行；没有共享防漂移物的，在「共享防漂移物」列写 `无（漂移敞口）`，
  它就是下一批要补的共享用例。
- 某对 Python 半边下线时，从表里删行，changelog 记一笔（含 golden/测试的对应删除）。
- 里程碑（P3/P5）以 design 文档为准；本页不另立时间表。
