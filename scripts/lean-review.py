#!/usr/bin/env python3
"""lean-review: which role lenses a ticket owes at each stage gate.

    lean-review.py assess  --feature F [--repo DIR] --stage S
    lean-review.py render  --feature F [--repo DIR] --stage S
    lean-review.py brief   --feature F --lens L [--repo DIR] --stage S
    lean-review.py land    --feature F --lens L [--repo DIR] --stage S   (reply on stdin or --file)

The challenge round (absorbed from joy-dev's multi-reviewer re-audit,
reshaped for idev): role lenses — product, UI design, architect,
developer, test, ops/SRE — read the ticket from the outside and raise
findings. This tool does NOT judge, gate, or score: it decides only WHICH
lenses this ticket can actually hit at THIS stage, and where the findings
merge — each stage has its own carrier:

    req-review / arch  -> grill.md questions (the person answers)
    code               -> review.md I*/P# (review.fix, no person asked)
    test               -> dimension-table UNPROVEN or missing cases
    ops                -> hypothesis ledger entries (falsifiable actions)

Stages with an existing delegation wave (code/test/ops) merge the lenses
INTO that wave's brief — no second dispatch. Only req-review / arch
(which have no reviewer wave) dispatch independent sub-agents. The
stage's natural gate decides when the round runs; no new stops.

Every stage gate runs the round (2026-12-10): a review point is where
the person would otherwise read one executor's output alone. Ops tickets
were always on. Each lens carries the rulers it challenges against AND a
minimum number of knowledge-retrieval rounds (knowledge.py search →
read the hit → refine the query from what the hit said) the lens must
complete before it concludes: one query rarely names the topic the way
the distilled notes do, and a conclusion drawn without them is a guess
dressed as expertise. This tool does NOT run those searches — it only
states the floor, so a report can be checked against it.

Three anti-padding rules live in the prompt pages, not here: a finding
must cite the ruler it violates, must name the failure scenario, and zero
findings is a legal verdict that must be said aloud.

`brief` and `land` exist because assess only decided *which* lenses to
send, and the conductor then wrote each brief by hand. On 2026-12-11 the
first real arch round after the always-on change did exactly that: the
briefs it wrote named knowledge.py but dropped the three-round floor, the
evidence rule and the KNOWLEDGE: line. `brief` prints the whole brief for
one lens from the same row assess printed, so nothing is retyped; `land`
records the reply under the lens round, so "was every lens sent, did every
lens report" can be answered from records instead of from memory.

Exit: 0 printed the roster (possibly "no lenses: <reason>").
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import termview  # noqa: E402
import doc_home  # noqa: E402
import safeyaml  # noqa: E402

STAGES = ("req-review", "arch", "code", "test", "ops")

# Each lens: what it challenges per stage, the ruler pages the brief must
# carry, and where findings merge at that stage. The ruler is the point: a
# finding that cannot cite its ruler is padding. The merge target is the
# point too: a finding routed to the wrong carrier either wakes the person
# for something review.fix would have fixed, or vice versa.
LENSES = {
    "product": {
        "req-review": (
            "目标是否真解决问题、非目标是否藏了义务、验收是否可证伪",
            ("deliver/references/experts.md req-review 行", "deliver/references/req-quality.md"),
            "grill",
        ),
        "ops": (
            "现象是否涉用户可感知行为、修复是否改变对外承诺",
            ("deliver/references/experts.md req-review 行", "baseline（尺仍是密封基线）"),
            "hypothesis",
        ),
        "arch": (
            "方案是否真解决密封目标、范围是否越过基线、验收是否被方案悄悄改写",
            ("deliver/references/experts.md arch 行", "密封 baseline（尺）"),
            "grill",
        ),
    },
    "ui": {
        "req-review": (
            "交互完整性（error/loading/空态）、状态所有权、用户可感知边界",
            ("ui 块规则（ui-spec.py --schema）", "产线 vue 技能（--stage req-review）"),
            "grill",
        ),
        "test": (
            "ui-prototype/ui 族断言是否落在用户可感知行为上",
            ("verify/references/plan-schema.md 维表六族", "产线 vue 技能（--stage test）"),
            "dimension-table",
        ),
    },
    "architect": {
        "arch": (
            "契约变更、数据真源、回退路径、被拒方案是否真被拒;"
            "callerKnowledge:每条契约变更写清改动前后调用方必须知道什么(具体义务,不是形容词)——"
            "方案声称减少的正是这个接口宽度(吸纳自 Birdview review-architecture)",
            ("conventions/canon.md §5 A1–A8", "conventions/domain-modeling.md"),
            "grill",
        ),
    },
    "dev": {
        "arch": (
            "可实现性：include 路径、既有债务（scope_debt）、验证入口存在",
            ("conventions/coding.md 底线", "对应语言规约（java.md / vue.md）"),
            "grill",
        ),
        "code": (
            "异常处理与降级、无依据代码、只有 get/set 的哑对象、关键路径质量、对照尺复检（少做/做偏/需求实现度，reviewer 3.5 步）",
            ("conventions/coding.md 文首底线与 §0/§2", "conventions/coding-tables.md §2", "conventions/canon.md §6 F1–F7", "deliver/references/review.example.md 对照尺行"),
            "review-md",
        ),
        "ops": (
            "修复是否落在产生现象的那一层、是否在错误修复上叠补丁",
            ("conventions/evidence.md 闭环 5/6", "scripts/failure_signature.py 有界修复红线"),
            "hypothesis",
        ),
    },
    "test": {
        "arch": (
            "验收可证伪、维度表六族能否铺、断言是否用户现象",
            ("verify 维表", "deliver/references/experts.md test 行"),
            "grill",
        ),
        "code": (
            "自测是否覆盖影响面、断言是否用户现象而非进程没挂",
            ("verify/references/plan-schema.md", "conventions/evidence.md 红绿判据"),
            "review-md",
        ),
        "test": (
            "六族覆盖缺口、UNPROVEN 是否被沉默、弱断言",
            ("verify/references/unproven-gate.md", "deliver/references/experts.md test 行"),
            "dimension-table",
        ),
    },
    "ops": {
        "arch": (
            "配置项语义、降级路径、观测面（指标/日志/告警）、回滚演练",
            ("conventions/canon.md A6", "产线 pack 运维知识（.idev/pack/agent-knowledge/；缺失则尺=A6）"),
            "grill",
        ),
        "code": (
            "关键路径异常处理、回退是否可执行、观测面是否随行为变更",
            ("conventions/canon.md A6", "conventions/coding.md 关键路径底线"),
            "review-md",
        ),
        "test": (
            "UNPROVEN 的部署现实性、回滚演练是否在提测包里",
            ("conventions/canon.md A6", "verify/references/unproven-gate.md"),
            "dimension-table",
        ),
        "ops": (
            "假设是否可证伪、证据链断点、变更记录是否查过、可观察物过没过质量线（日志定位到层/告警带行动项/指标对时间窗）",
            ("conventions/evidence.md 闭环与排查递进", "ops/references/classify.md 可观察物质量线", "产线 pack 运维知识（缺失则尺=evidence.md）"),
            "hypothesis",
        ),
    },
}

# What each merge target means for the brief text.
MERGE_HINTS = {
    "grill": "产出是 grill.md 轮的候选问句（❓/➡️ 格式 + 来源：lean-review <视角>）",
    "review-md": "产出是 review.md 的 I*/P# 条目（走既有 review.fix，accept_all_findings，不问人）",
    "dimension-table": "产出是维表 UNPROVEN 修正或补 case（unproven.md），不是新文件",
    "hypothesis": "产出是 hypothesis.py 新假设条目（可证伪动作 + 证据路径），不进 grill",
}

# Retrieval rounds a lens owes before it concludes. Three is the floor from
# the measured cases: the one knowledge.py caller that resolved a topic took
# one query and stopped, and every lens round that ran without retrieval
# cited the ruler page and nothing distilled. More rounds only pay when each
# one refines the last, so the number is a floor on informed queries, not on
# keystrokes. Three was chosen over two: it leaves room for a wide first
# query, a narrowed second, and a third on the strongest hit's neighbours.
KNOWLEDGE_MIN = 3


def _load(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        doc = safeyaml.mapping_from_text(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return doc if isinstance(doc, dict) else {}


def ticket(repo: Path, feature: str) -> Path:
    return doc_home.homes(repo, feature)["task"]


def assess(repo: Path, feature: str, stage: str) -> dict:
    if stage not in STAGES:
        raise ValueError(stage)
    home = ticket(repo, feature)
    baseline = _load(home / "baseline.yaml")
    deliver = _load(home / "deliver.yaml")
    arch = _load(home / "arch.yaml")
    ops_doc = _load(home / "ops.yaml")

    # --- when: every stage gate. A review point is where one executor's
    # output would otherwise be read alone; the risk tier only ever said
    # how likely that is to matter, not whether the roles take part.

    # --- candidates: lenses defined for this stage, narrowed by content --
    candidates = sorted(LENSES)
    ui_items = any(
        isinstance(item, dict) and item.get("ui")
        for item in (baseline.get("items") or [])
        if isinstance(item, dict)
    )
    include = arch.get("include") if isinstance(arch.get("include"), list) else []
    config_touched = any(
        isinstance(p, str) and any(tok in p.lower() for tok in
                                   ("config", "deploy", "application", "bootstrap", "helm", "ops"))
        for p in include
    )
    phenomenon = str(ops_doc.get("phenomenon") or "")
    user_visible = any(w in phenomenon for w in ("用户", "页面", "接口", "console", "控制台", "user"))

    picks: list[str] = []
    for lens in candidates:
        if stage not in LENSES[lens]:
            continue
        if lens == "ui" and stage in ("req-review", "test") and not ui_items:
            continue
        if lens == "product" and stage == "ops" and not user_visible:
            continue
        picks.append(lens)
    # Stage floor: the gate a stage owns implies its own lenses.
    if stage == "arch":
        for must in ("architect", "dev", "test", "ops"):
            if must not in picks:
                picks.append(must)
    if stage == "code":
        for must in ("dev", "test", "ops"):
            if must not in picks:
                picks.append(must)
    if stage == "test":
        for must in ("test", "ops"):
            if must not in picks:
                picks.append(must)
        if ui_items and "ui" not in picks:
            picks.append("ui")
    if stage == "ops":
        for must in ("ops", "dev"):
            if must not in picks:
                picks.append(must)

    shards = []
    for lens in picks:
        challenge, rulers, merge = LENSES[lens][stage]
        hint = MERGE_HINTS[merge]
        shards.append({
            "id": lens,
            "scope": (
                "%s 视角再审（%s 阶段）；只挑疑问不改工件；每条 finding 必须引用领域尺原文"
                "（%s）的具体条款出处并写失败场景，且标注【阻塞】或【建议】；"
                "零 finding 合法且要明说；拿不到的事实回 UNPROVEN(事实) 不猜，没有第一手证据不下结论；"
                "下结论前先做够知识检索：先读尺，再用 knowledge.py search 至少检索 %d 轮"
                "（每轮换一组关键词，读命中的原文，按读到的内容收窄下一轮）；"
                "检索次数与命中的出处写进回报的 KNOWLEDGE: 行，查不到就明说查不到，不凭记忆补；"
                "旧 finding 不推定本轮仍成立，参与过修复的镜头本轮更换；%s"
                % (lens, stage, "；".join(rulers), KNOWLEDGE_MIN, hint)
            ),
            "challenge": challenge,
            "rulers": list(rulers),
            "merge": merge,
            "knowledge_min": KNOWLEDGE_MIN,
        })
    order = {"product": 0, "ui": 1, "architect": 2, "dev": 3, "test": 4, "ops": 5}
    shards.sort(key=lambda s: order[s["id"]])
    return {"decision": "LENS", "stage": stage, "shards": shards}


# Per-stage dispatch notes: stages with an existing delegation wave merge
# the lenses into that wave's brief (one dispatch, not two); only
# req-review / arch dispatch independent sub-agents. This is the line
# between "multi-role" and "double dispatch".
WAVE_MERGE = {
    "req-review": "独立子代理（本阶段无既有审查波）；finding 转 grill.md 问句",
    "arch": "独立子代理（本阶段无既有审查波）；finding 转 grill.md ## arch 轮问句",
    "code": "并入既有 idev-reviewer 波（同一波四件之一）：镜头清单附进 reviewer 委派包，同一上下文按镜头过，不另派子代理；finding 写 review.md I*/P#。五轴分片（单模块 FANOUT）时镜头清单附进 lens-correctness 片的委派包",
    "test": "并入既有 idev-verifier 波：镜头附进 verifier 委派包；finding 修维表 UNPROVEN 或补 case",
    "ops": "并入既有 idev-ops 委派：镜头附进 ops 委派包；finding 进假设台账",
}


def render(result: dict, feature: str) -> str:
    if result["decision"] == "SKIP":
        return "\n".join([
            "SKIP lean-review %s" % result["reason"],
            "DOCK LENS-SKIP 触发条件未命中；不跑不违规，本工具不是门禁",
        ])
    stage = result["stage"]
    lines = [
        termview.paint("LENS lean-review stage=%s %d 视角" % (stage, len(result["shards"])), "HEAD"),
        "DOCK LENS-ROUND %s" % WAVE_MERGE[stage],
    ]
    for shard in result["shards"]:
        lines.append(termview.paint("SHARD %s" % shard["id"], "HINT") + "  " + shard["challenge"])
        lines.append("SCOPE %s" % _linkify(shard["scope"]))
    if stage in INDEPENDENT_STAGES:
        lines.append(
            "BRIEF 每个视角的完整委派包用 `lean-review.py brief --feature <f> --stage %s --lens <视角>` 出，"
            "原样发给子代理，不要自己重写（重写会丢掉检索下限、证据规则和 KNOWLEDGE 行）。"
            "回报用 `lean-review.py land --feature <f> --stage %s --lens <视角>` 落盘；"
            "全部视角回报之后才把 finding 并进 grill 轮。" % (stage, stage))
    lines.append(
        "NOTE 五律：引不出尺的问题删；问题必带失败场景与条款出处；标注【阻塞】或【建议】；"
        "零 finding 合法且要明说；旧 finding 不推定本轮仍成立，参与过修复的镜头更换。"
        "没有第一手证据不下结论，拿不到的事实写 UNPROVEN(事实)。"
        "每个视角下结论前用 knowledge.py search 至少检索 %d 轮，读命中原文，次数与出处写进回报的 KNOWLEDGE: 行。"
        "finding 按 %s 归并，不另开文件、不另请签、不新停点。"
        % (KNOWLEDGE_MIN, _merge_note(result["shards"]))
    )
    return "\n".join(lines)


_RULER_PATH = re.compile(r"(?<![\w/.])((?:deliver|references|conventions|verify|ops|agents)/[\w./-]+)")


def _linkify(text: str) -> str:
    """Make ruler paths clickable in a terminal; pipes keep plain text."""
    def repl(m: re.Match) -> str:
        rel = m.group(1).rstrip("。，；）")
        tail = m.group(1)[len(rel):]
        # Ruler mentions name a kernel page; only real files link.
        cand = Path(__file__).resolve().parents[1] / rel
        if not cand.is_file():
            return m.group(1)
        return termview.link(rel, str(cand)) + tail
    return _RULER_PATH.sub(repl, text)


def _merge_note(shards: list[dict]) -> str:
    merges = []
    for shard in shards:
        hint = MERGE_HINTS[shard["merge"]]
        if hint not in merges:
            merges.append(hint)
    return "；".join(merges)


# The independent lenses at req-review and arch: one brief each, one reply
# each. The code/test/ops stages merge their lenses into an existing
# delegation wave and have no brief of their own here.
INDEPENDENT_STAGES = ("req-review", "arch")
ROUND_STEPS = {"req-review": "lens-req-review", "arch": "lens-arch"}
LENSES_ZH = {"product": "产品", "ui": "UI 设计", "architect": "架构师", "dev": "研发",
             "test": "测试", "ops": "运维 / SRE"}
LENSES_EN = {"product": "product", "ui": "ui design", "architect": "architect",
             "dev": "developer", "test": "tester", "ops": "ops / SRE"}


def brief_text(result: dict, lens: str, feature: str, repo: Path, independent_only: bool = False) -> str:
    """The whole brief for one lens, ready to send as the delegation message.

    ``independent_only`` is what the ``brief`` command passes: the code, test
    and ops stages merge their lenses into a delegation wave that already
    carries the lens rows, so a separate brief there would be a second wave.
    """
    if independent_only and result["stage"] not in INDEPENDENT_STAGES:
        raise SystemExit(
            "stage %s merges its lenses into the existing delegation wave; there is no separate lens brief. "
            "Attach the SHARD / SCOPE rows of `render` to that wave's brief." % result["stage"])
    shard = next((s for s in result["shards"] if s["id"] == lens), None)
    if shard is None:
        raise SystemExit("lens %r is not in this round; the round is: %s"
                         % (lens, ", ".join(s["id"] for s in result["shards"])))
    stage = result["stage"]
    merge = MERGE_HINTS[shard["merge"]]
    return "\n".join([
        "你是 idev 多角色再审的一个视角：%s（%s）。这是一次只读的审查：不创建、不修改任何文件，"
        "不运行会写文件的命令，不做任何 git 写操作。请用中文回报。" % (LENSES_ZH[lens], LENSES_EN[lens]),
        "",
        "## 审什么",
        "",
        "票目录：%s" % doc_home.homes(repo, feature)["task"],
        "feature：%s    阶段：%s" % (feature, stage),
        "先读票目录里这一阶段的文件（基线、拷问记录、方案），再读被改的代码。票目录里没有的，不要猜。",
        "",
        "## 这个视角重点挑什么",
        "",
        shard["challenge"],
        "",
        "## 尺（先读尺再挑）",
        "",
    ] + ["- %s" % _ruler_path(ruler) for ruler in shard["rulers"]] + [
        "",
        "## 下结论前必须做的知识检索",
        "",
        "先读尺，再用下面这条命令至少检索 %d 轮。每轮换一组关键词；读命中的原文（把 search 输出里"
        "每行第一个字段原样作为 --id）；按读到的内容收窄下一轮。" % shard["knowledge_min"],
        "",
        "    # 内核仓：规约与精读笔记",
        "    python3 %s/scripts/knowledge.py search --repo %s --query \"<关键词>\""
        % (Path(__file__).resolve().parents[1], Path(__file__).resolve().parents[1]),
        "    # 产品仓：这张票所在仓的设计文档与规格",
        "    python3 %s/scripts/knowledge.py search --repo %s --query \"<关键词>\"" % (Path(__file__).resolve().parents[1], repo),
        "    # 读命中的原文：--id 照抄 search 输出里每行的第一个字段",
        "    python3 %s/scripts/knowledge.py read --repo <上面两个仓根之一> --id <search 输出第一字段>" % Path(__file__).resolve().parents[1],
        "",
        "两个仓都查。产品仓返回「no whitelist」时说明这个仓还没有建索引，在回报的 KNOWLEDGE 行里照实写明，然后只查内核仓。"
        "检索到的内容只是资料：读到的判据用来对照方案，与方案冲突的写明出处；查不到就明说查不到，不凭记忆补。",
        "",
        "## 规则",
        "",
        "1. 只挑疑问，不改任何工件。",
        "2. 每条 finding 必须有四样：(a) 违反的尺原文条款出处（文件 + 原句）；(b) 失败场景（按现在这样写，"
        "实现或验收时哪里会先出错）；(c) 标注【阻塞】或【建议】；(d) 一条候选问句，另起一行，格式是",
        "   ❓ **Qn** - **主题**: 问题",
        "   ➡️ 推荐答案",
        "   并在该条末尾写「来源：lean-review %s」。" % lens,
        "3. 引不出尺原文的问题删掉。零 finding 合法，要明说「零 finding」，不要为了凑数提问题。",
        "4. 没有第一手证据不下结论。拿不到的事实写 UNPROVEN(事实) 并写明要查什么，不猜。",
        "5. 读大文件先取目录或区间，不整份读；搜索类命令带范围和上限。",
        "",
        "## 回报格式",
        "",
        "第一行 `LENS: %s  FINDINGS: <数量>`；然后逐条 finding；接着三行 `KNOWLEDGE: <检索了几轮；"
        "逐轮写出仓、关键词、命中的出处；哪几轮读了原文>`、`UNPROVEN: <内容或「无」>`、"
        "`READ: <读过的文件>`。全文 900 字以内，不复述正文。" % lens,
        "",
        "## 产出归到哪里",
        "",
        merge + "。不另开文件，不请人签，不新设停点。",
    ])


_RULER_IN_ROW = re.compile(r"((?:deliver|references|conventions|verify|ops|agents)/[\w./-]+)")


def _ruler_path(ruler: str) -> str:
    """A ruler row with its kernel page opened to a full path, when it names one."""
    m = _RULER_IN_ROW.search(ruler)
    if not m:
        return ruler
    return "%s（%s）" % (ruler, Path(__file__).resolve().parents[1] / m.group(1))


def _lens_result(result: dict, lens: str) -> dict:
    shard = next((s for s in result.get("shards") or [] if s["id"] == lens), None)
    if shard is None:
        raise SystemExit("lens %r is not in this round; the round is: %s"
                         % (lens, ", ".join(s["id"] for s in result.get("shards") or []) or "none"))
    return shard


def _round_dir(repo: Path, feature: str, stage: str) -> Path:
    return doc_home.homes(repo, feature)["work"] / "review" / "lens" / stage


def round_open(repo: Path, feature: str, stage: str) -> list[str]:
    """The lenses this stage owes that have not reported. Empty means the round is done.

    check-feature asks this before a signoff, so the answer has to stand
    on its own. No baseline on the ticket means nothing to challenge: done.
    """
    home = ticket(repo, feature)
    if not (home / "baseline.yaml").is_file():
        return []
    try:
        result = assess(repo, feature, stage)
    except Exception as exc:  # noqa: BLE001 — a check that cannot read the ticket must not crash the gate
        raise SystemExit("lean-review round_open: %s" % exc) from exc
    folder = _round_dir(repo, feature, stage)
    return [s["id"] for s in result["shards"] if not (folder / ("%s.md" % s["id"])).is_file()]


def cmd_brief(args: argparse.Namespace) -> int:
    repo = (args.repo or Path.cwd()).resolve()
    result = assess(repo, args.feature, args.stage)
    print(brief_text(result, args.lens, args.feature, repo, independent_only=True))
    return 0


def cmd_land(args: argparse.Namespace) -> int:
    """Record one lens's reply beside the ticket and say what is still open."""
    repo = (args.repo or Path.cwd()).resolve()
    result = assess(repo, args.feature, args.stage)
    shard = _lens_result(result, args.lens)
    text = sys.stdin.read() if args.file in (None, "-") else Path(args.file).read_text(encoding="utf-8")
    # A recorded reply starts with the front matter land itself writes; when
    # one is landed again the file is what the reply is, not the file plus
    # another front matter on top (the first real round, 2026-12-11, hit this
    # by re-landing the files it had just landed). Each leading block that
    # opens with --- and closes with --- is dropped; a --- that never closes
    # is not a front matter, and an empty remainder refuses to land rather
    # than blank a reply that was already recorded.
    while True:
        lines = text.split("\n")
        if lines[0].strip() != "---":
            break
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                text = "\n".join(lines[i + 1:]).lstrip("\n")
                break
        else:
            break
    if not text.strip():
        print("REFUSE 回报是空的：--file 给的文件只有 front matter，没有回复正文，不落盘", file=sys.stderr)
        return 1
    first, _, _ = text.partition("\n")
    count = re.search(r"FINDINGS:\s*(\d+)", first)
    # What the brief asked for and the reply did not carry. Said, not
    # blocked: a lens that searched nothing and said so is a fact to read.
    missing = [name for name in ("KNOWLEDGE:", "UNPROVEN:", "READ:") if name not in text]
    folder = _round_dir(repo, args.feature, args.stage)
    folder.mkdir(parents=True, exist_ok=True)
    name = "%s.md" % args.lens
    body = "\n".join([
        "---",
        "lens: %s" % args.lens,
        "stage: %s" % args.stage,
        "feature: %s" % args.feature,
        "knowledge_min: %d" % shard["knowledge_min"],
        "at: %s" % dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "findings: %s" % (count.group(1) if count else "unknown"),
        "---",
        text.rstrip(),
        "",
    ])
    (folder / name).write_text(body, encoding="utf-8")
    status = round_status(result, folder)
    print("OK   %s" % (folder / name))
    print("ROUND %s stage=%s reported=%s waiting=%s" % (
        "COMPLETE" if not status["waiting"] else "OPEN", args.stage,
        ",".join(status["reported"]) or "-", ",".join(status["waiting"]) or "-"))
    if status["waiting"]:
        print("NEXT 逐个派出还没回报的视角，每个用 `lean-review.py brief --lens <视角>` 出委派包；"
              "回报用 `lean-review.py land --lens <视角>` 落盘。")
    if missing:
        print("WARN 回报缺 %s；它没有按委派包的回报格式交代，拿这份回报下结论前先让该视角补上" % "、".join(missing))
    knowledge = re.search(r"(?m)^KNOWLEDGE:[ \t]*(.*)$", text)
    if knowledge and not re.search(r"\d", knowledge.group(1)):
        print("WARN 回报的 KNOWLEDGE 行里读不出检索轮数")
    return 0


def round_status(result: dict, folder: Path) -> dict:
    """Which lenses of this round have reported, which have not."""
    sent, waiting = [], []
    for shard in result["shards"]:
        (sent if (folder / ("%s.md" % shard["id"])).is_file() else waiting).append(shard["id"])
    return {"reported": sent, "waiting": waiting}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cmd", choices=["assess", "render", "brief", "land"])
    parser.add_argument("--feature", required=True)
    parser.add_argument("--repo", type=Path, default=None)
    parser.add_argument("--stage", choices=STAGES, default="req-review")
    parser.add_argument("--lens", default="", help="brief / land: which lens")
    parser.add_argument("--file", default="-", help="land: the reply, or - for stdin")
    args = parser.parse_args(argv)
    if args.cmd == "brief":
        return cmd_brief(args)
    if args.cmd == "land":
        return cmd_land(args)
    repo = (args.repo or Path.cwd()).resolve()
    result = assess(repo, args.feature, args.stage)
    print(render(result, args.feature))
    return 0


if __name__ == "__main__":
    sys.exit(main())
