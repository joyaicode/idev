---
module: docs
parent: idev
---

# 产线文档

由 `idev` 在交付里归类和落盘产线文档时调起。本目录不是独立 Skill。它不另定目录，也不另写问法。

| 认什么 | 打开 |
|---|---|
| 目录 | `~/.cursor/skills/setup-agents-docs/SKILL.md` 的 Rule 4（feature slug）和 Rule 10（`docs/` 目录表） |
| 问句 | `~/.cursor/skills/grilling/SKILL.md` |

两份都打不开时，先跑 `bash ~/.cursor/skills/idev/scripts/link-companion-skills.sh`。仍打不开就停，不要临场发明一套 `docs/` 布局。

`setup-agents-docs` 的一次性安装（explore、确认、写 `AGENTS.md`）不是每张票的步骤。只有人明确要给还没有这套文档的仓库做初始化时，才按那份技能的 How to run 执行。

## 何时与交付一起打开

- S1 落票，以及写需求、规格、测试设计、票目录之前。与 `deliver/SKILL.md`、grilling 同一轮打开。
- S5 契约或经验回填。
- 本轮要新建或移动产线文档。

总结知识库或写文档小结之前，先 `bash ~/.cursor/skills/idev/scripts/codegraph-sync.sh --repo <仓根> docs`。代码没变会跳过。时刻只认 `references/boost.md`「索引何时更新」。`docs.backfill` / `docs.changelog` 同样先跑这一条。

**写人读文档与阶段小结时自动打开 show-me**（`~/.cursor/skills/show-me/SKILL.md`，可选同伴；缺则不挡交付，正文按本页体例写）。本条就是 show-me 要的「activated skill 委派」授权：进入本页所辖场景（S5 回填、`docs.changelog` 任务小结、`design.md` 方案叙述、阶段收口小结）**不需要人点名**，由当前执行模块自动打开并在有图表诉求处直接使用。用法：调用树、文件树、组件树、mermaid、diff 或聚焦 HTML，选能说清当前那一点的最小视图，放在它支撑的那段正文旁边，不另起一份只装图的文档。专业知识文档的图仍走 archify，不用 show-me 替代。

执行模块仍只开一个。本技能和 grilling 一样，是交付时额外打开的同伴技能。

## 落点

```bash
python3 ~/.cursor/skills/idev/scripts/lib/doc_home.py --repo <仓根> --feature <feature> --key task
python3 ~/.cursor/skills/idev/scripts/lib/doc_home.py --repo <仓根> --feature <feature> --key work
```

`--key task` 是交付票。`--key work` 是审查和根因过程。其余键：`prd`、`spec`、`test-case`、`patrol`、`deliver`、`plan`。

仓库已经同时有 Matt Pocock 的 feature slug 和 grilling 时，交付物归进规范目录。同一份交付物也在 `.idev/` 时，读规范目录里的那份，副本留在磁盘上，不覆盖规范正文。审查和根因的中间文件读 `--key work`。

还没有这套文档时，不在仓库根新建 `docs/`。阶段状态写 `.idev/task/<feature>/`，人读稿写 `.idev/docs/` 下同名相对路径。问句仍按 grilling 写。票只存在于一边时，留在那边。

## 规范里的同一 feature

一个需求一个 kebab-case `<feature>`。下面四条是 setup-agents-docs Rule 4，不是 idev 自定的：

| 角色 | 已有规范时 | 还没有这套文档时 |
|---|---|---|
| 需求 | `docs/prd/<feature>.md` | `.idev/docs/prd/<feature>.md` |
| 人读规格 | `docs/spec/<feature>.md`（仓声明 `docs/specs/` 时用复数） | `.idev/docs/spec/<feature>.md` |
| 测试设计 | `docs/test-case/<feature>.md` | `.idev/docs/test-case/<feature>.md` |
| 本地 issue 与 idev 机读票 | `docs/task/<feature>/` | `.idev/task/<feature>/` |

Rule 10 里其余目录（`docs/adr/`、`docs/convention/`、`docs/agents/`、`docs/prototype/` 等）有内容才建，不预铺空目录。不使用 `.scratch/`。

产线 `AGENTS.md` 或 `docs/agents/issue-tracker.md` 写了 `docs/specs/` 时，规格目录就是复数 `docs/specs/`，不要改名成 `docs/spec/`。没写时用上表的 `docs/spec/`。`.idev/docs/` 下一律用 `spec/`。另一种拼法下只有一份时仍读那份。两份同时在时，以规格目录那份为准：把另一份里还没有的正文并入，然后删除另一份。巡检包是同一测试设计目录下的 `<feature>-patrol.yaml`。

交付物放在票目录里，文件名以各模块契约为准：交付看 `deliver/references/deliver-schema.md`（`baseline.yaml`、`req.yaml`、`deliver.yaml` 等），验证看 `verify/references/plan-schema.md`（`verify/plan.yaml`、`unproven.md`），配方看 `references/workflow-schema.md`（`workflow/run.yaml`）。另有本页的 `grill.md`。契约里没有的文件名不要临场新建。规范目录里还可以有 setup-agents-docs 的 `issues/`。

审查和根因分析的中间文件用 `doc_home.py --key work`，已有规范文档时固定是 `.idev/task/<feature>/`：`review.md`、`review/`、`hypotheses.yaml`、`lessons.yaml`、`ops.yaml`、`lessons/`。最终交付物才写入上面的工程文档。两边同时存在时，过程文件读 `.idev` 那份；只有旧的票目录里还有一份时，先读那份。

## 体例

审过的需求和规格是人机同一份，也是权威。规格复述密封基线，与需求同一批 item id。一处写事实，别处写路径和 id。方案、测试设计、评审、测试报告进索引只作对照；与审过的需求或规格冲突就停。不把规约抄进票，也不把票正文抄进规约。没有的节写「无」，不删标题。骨架以各 example 为准，这里不另抄一份。

面向人另交的专业知识文档不改写需求和规格。先对该票跑 `python3 ~/.cursor/skills/idev/scripts/claims.py ingest --feature <f>`，再跑 `python3 ~/.cursor/skills/idev/scripts/claims.py calibrate --feature <f>`。退出码非 0 就停，不生成。通过后，正文只写这份知识库里已有的句子，以审过的需求和规格为准。图用 archify（`~/.cursor/skills/archify`）：先校验，通过后才交付 HTML。archify 不装进内核。生成稿不回写权威，之后也不当作知识库。

整理存量时，拆掉过时的人读产物：方案叙述、测试设计叙述、评审、测试报告、另交的知识稿和 archify 图。留下审过的需求、规格、密封基线、代码、规约和已晋升经验。然后按上一段的生成步骤重做。没点名的仓不删。

| 文档 | 人读 | 机读 | 只写什么 |
|---|---|---|---|
| 需求 | `docs/prd/<feature>.md` | `baseline.yaml` 的 `goal` / `items` / `non_goal` | 同一批 item id。问句只在 `grill.md` |
| 设计 | `<票目录>/design.md` 六节 | `arch.yaml` | 目标节只照抄 `goal` 一句。配置若新增，方案里给一句解释和一例 |
| 测试用例 | `docs/test-case/<feature>.md` | `verify/plan.yaml` | 一条 `case_intent` 一条 case。步骤只在 plan |
| Review | `doc_home.py --key work` 的 `review.md` | — | 少做 / 多做 / 编码规范 / 扫描。编码规范节由 `idev-reviewer` 写。这是过程文件，不进工程文档 |
| 测试报告 | `<票目录>/verify/report.md` | `plan.yaml` 的 `cases[].status` | 只索引 PASS / FAIL / UNPROVEN，不重写用例正文 |

改了 item、slice 或 case 的 id，同一轮改所有引用。人读稿和机读稿对不上时，以密封基线为准，改人读稿。

三处 review 不是同一份：

| 路径 | 是什么 |
|---|---|
| `doc_home.py --key work` 的 `review.md` | idev 编码评审，code 阶段对照基线。过程文件 |
| `<票目录>/reviews/` | checklist 记录，有真实 checklist 才建 |
| `.idev/reviews/` | 执行残留。`execution-clean` 只删这里 |

整仓代码审查过程不记入工程文档。feature `code-review` 的票目录固定是 `.idev/task/code-review/`，不进 `docs/`。有交付物的 feature 也一样：审查和根因过程写 `--key work`，交付物写 `--key task` 与人读文档。

## 问句

未决问句只写在该 feature 的 `grill.md`。下面三行各自单独成行：

```
convention: grilling
frontier: empty
shared_understanding: true
```

正文用 grilling 的问句行（`❓ **Q1** - **主题**:`）和推荐答案行（`➡️`）。`frontier` 只许 `empty` 或 `open`，且各只出现一次。基线 `sealed: true` 时这份文件必须在，且 `frontier: empty`、`shared_understanding: true`。

`baseline.yaml` 里若还有 `status: open` 或未清空的 `objections`，关闭的 `grill.md` 盖不过去。新的未决问题写进 `grill.md`，不要在 YAML 里再开一份问句。grilling 接着问时读同一票目录的 `baseline.yaml` 和规格文件。

## 冲突

已有的规范文档优先于 `.idev` 里的同名副本。人读规格与密封基线不一致时，改规格，不改基线（除非人 reopen）。

已经写在 `.idev/task/` 或 `.idev/docs/` 的票不是执行残留，清理不删。产品仓用 `.idev/*` 忽略残留时，若还有这类票，保留 `!.idev/task/`、`!.idev/task/**`、`!.idev/docs/`、`!.idev/docs/**`。

密封 `baseline.yaml` 的 item 不因后确认改写。后确认进 `docs/adr/` 或 `docs/convention/`。规格已落地则规格文件只留指针。验收报告写明「密封原文 vs 现行代码」，禁止为了绿测去改基线。
