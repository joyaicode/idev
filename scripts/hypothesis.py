#!/usr/bin/env python3
"""The hypothesis ledger for root-cause work.

conventions/evidence.md requires that every step designs a case and proves
it before the next step is decided, and that a root cause is only written
once the original symptom has gone red at least once. Hypotheses used to
live in the conversation, where they cannot be counted or revisited.

    hypothesis.py add   --feature F --claim "..." [--case "..."]
    hypothesis.py list  --feature F
    hypothesis.py set   --feature F --id H1 [--case ...] [--evidence P]
                        [--repro yes|no|pending] [--status open|proven|disproven]
    hypothesis.py check --feature F

The ledger is <ticket home>/hypotheses.yaml. check exits 1 on a finding.

    hypothesis.py candidates --feature F            # 候选原因与排除状态
    hypothesis.py blast --feature F --id H1 \
        --baseline CASE --guard CASE                # 修复前后的影响范围用例
    hypothesis.py alert-ingest --feature F --alert-text "<告警原文>" \
                        [--alert-file <path>] [--kind runtime]
                                                        # 告警结构化入账（只认原文不猜）

Disproven hypotheses are kept, never deleted: a ruled-out path is part of
the evidence chain and keeps the next round from walking it again.

## Three kinds of rigour this enforces

**证据分级.** evidence.md ranks材料: AI 反馈不可信, 文档不可信, 代码逻辑可信.
A log line proves a symptom happened; it does not prove *why*. So a root
cause needs at least one `code:` tier evidence — a file:line whose logic
explains the symptom. `check` reports which tier each item rests on.

**穷举候选.** 「推导并论证可能引起问题的所有原因」means the ruled-out ones
are part of the answer. A single proven hypothesis with no siblings is
suspicious: either nothing else was ever considered, or alternatives were
dismissed in someone's head. Candidates make that visible.

**影响范围.** evidence.md step 4 asks for three case classes: 正确性 (red to
green), 影响范围 (paths that must not change), 验收 (the symptom is gone).
The middle one is the one that gets skipped, and it is the one that catches
a fix that breaks something else. `blast` records it per hypothesis.

**证据充分性.** "proven" claims the alternatives are closed, not just that
the evidence fits: 与结论不矛盾 ≠ 别的解释已排除. `sufficiency` names which
sibling hypotheses the evidence excludes and what is still missing. A
proven item without it fails `proven-needs-sufficiency`.
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import kind_agents  # noqa: E402
import safeyaml  # noqa: E402

sys.path.insert(0, str(kind_agents.kernel_root() / "scripts" / "lib"))
try:
    import doc_home  # noqa: E402
    import runsc_probe  # noqa: E402
except ImportError:
    print(f"BLOCKED cannot import doc_home from {kind_agents.kernel_root()}; set IDEV_ROOT", file=sys.stderr)
    raise SystemExit(2) from None

REPRO = ("pending", "yes", "no")

# Evidence tiers, weakest to strongest. evidence.md: 代码逻辑可信, 文档不可信.
# A log proves the symptom occurred; only code logic explains why.
# Evidence strength. Two lists drifted here once — TIERS stopped at four
# kinds while EVIDENCE_KINDS grew to eight, so monitoring, traces, config,
# release records and artifact identity were all collapsed into "log".
# TIERS is now derived from one place: EVIDENCE_KINDS below, ordered.
TIER_WHY = {
    "doc": "文档/注释 —— 不可信,只是线索",
    "log": "日志/响应 —— 证明现象发生了,不证明为什么",
    "metric": "监控曲线 —— 证明影响范围与时间窗,不证明机制",
    "trace": "调用链 —— 证明走到了哪里,不证明为什么那样走",
    "config": "配置 —— 证明当时的设定是什么",
    "change": "发布/变更记录 —— 证明什么时候动过什么",
    "artifact": "产物身份 —— 证明跑的是哪一份代码(与源码逻辑互证)",
    "repro": "可复现用例 —— 证明能触发,仍需解释机制",
    "code": "代码逻辑(file:line)—— 解释机制的那一层",
}

# A file:line reference is what "code tier" means in practice.
CODE_REF = re.compile(r"[\w./-]+\.\w+:\d+")

# 关键判断至少双证据: one signal can only be marked 待验证. Two *independent*
# kinds corroborating each other is what makes a conclusion checkable —
# error log with monitoring, code path with a config change.
EVIDENCE_KINDS = {
    "code": re.compile(r"[\w./-]+\.\w+:\d+"),
    "doc": re.compile(r"(?i)\.md\b|readme|wiki|文档|注释"),
    "log": re.compile(r"(?i)\.log\b|logs?/|日志|stderr|stdout"),
    "metric": re.compile(r"(?i)监控|metric|grafana|dashboard|qps|latency|p99"),
    "trace": re.compile(r"(?i)trace|调用链|span|traceid"),
    "config": re.compile(r"(?i)\.ya?ml\b|\.properties\b|\.conf\b|配置|config"),
    "change": re.compile(r"(?i)发布|变更|deploy|release|commit\s*[0-9a-f]{7}|回滚"),
    "repro": re.compile(r"(?i)用例|case|复现|repro|test"),
    # The artifact's own build identity: a different question from "what
    # does the code say", which is why the two corroborate each other.
    "artifact": re.compile(
        r"(?i)artifact-match|git\.properties|MANIFEST|产物.*(?:commit|版本|身份)|"
        r"\bAHEAD\b|产物自述|构建时间"),
}
# Weakest to strongest. Derived from EVIDENCE_KINDS so the two can never
# disagree again: adding a kind without placing it here fails tier_check().
TIER_ORDER = ("doc", "log", "metric", "trace", "config", "change",
              "artifact", "repro", "code")
TIERS = TIER_ORDER


def tier_check() -> list[str]:
    """Every evidence kind must have a rank and a reason. One list, checked."""
    problems = []
    for k in EVIDENCE_KINDS:
        if k not in TIER_ORDER:
            problems.append(f"{k} 有匹配规则但没有强度排序(TIER_ORDER)")
        if k not in TIER_WHY:
            problems.append(f"{k} 有匹配规则但没有说明(TIER_WHY)")
    for k in TIER_ORDER:
        if k not in EVIDENCE_KINDS:
            problems.append(f"{k} 在排序里但没有匹配规则(EVIDENCE_KINDS)")
    return problems
# 调用链必须穿透: a service that merely reports an error is usually relaying
# someone else's failure. The root cause has to bottom out somewhere that
# cannot pass the blame on.
TERMINAL = re.compile(
    r"(?i)数据库|database|\bdb\b|mysql|redis|缓存|cache|kafka|消息|mq|"
    r"第三方|third[- ]party|外部依赖|upstream\s*api|业务输入|入参|配置项|"
    r"磁盘|disk|内存|oom|网络|network|dns")
# Anchoring at line start missed the common Chinese form 「商品服务」 —
# which is exactly the case this check exists for.
MIDDLE_ONLY = re.compile(
    r"(?i)[\w.-]*(?:service|svc|gateway)\b|\bapi\b|"
    r"[一-鿿]{1,6}服务|网关|中台|接口层|上游服务")
STATUS = ("open", "proven", "disproven", "parked")
# 数据症状先实测（2026-12-17 zk 教训）：「列表/数字/数据不对」类现象，第一条
# 假设的证据里应有一次直接的数据面实测（请求/SQL/查询输出）；绕过实测直接立
# 机制假设（读代码/推理标签语义），就是那轮绕了一小时才结案的形态。
DATA_SYMPTOM = re.compile(r"(?i)列表|数据|数字|计数|total|条数|缺失|不显示|看不到|统计")
# 实测证据的形态：一次请求/响应、一条 SQL、一份查询输出文件。
PROBE_EVIDENCE = re.compile(
    r"(?i)\.(log|json|txt|out|csv)\b|request|response|请求|响应|查询|select\b|sql\b"
    r"|curl\b|实例数|= *[0-9]+ *行|rows?")


def ledger_path(feature: str, repo: Path | None) -> Path:
    base = (repo or Path.cwd()).resolve()
    return doc_home.intermediate(base, feature, "hypotheses.yaml")


def load(path: Path, feature: str) -> dict:
    """The ledger, or a fresh one. A broken file starts over rather than crashing."""
    if path.is_file():
        data = safeyaml.mapping(path)
        if data is None:
            print(f"WARN unreadable ledger, starting a fresh one: {path}", file=sys.stderr)
        else:
            data.setdefault("items", [])
            if not isinstance(data["items"], list):
                print(f"WARN items is not a list, reset: {path}", file=sys.stderr)
                data["items"] = []
            # The sibling evidence dir is where a root-cause round leaves its
            # hN-* files; check() compares those Ns against the ledger ids.
            # Derived here so every caller (cmd_check, cmd_set, cmd_add)
            # carries it without each one remembering.
            candidate = path.parent / "verify" / "evidence"
            if candidate.is_dir():
                data["_evidence_dir"] = str(candidate)
            return data
    return {"schema_version": 1, "feature": feature, "items": []}


def save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # _-prefixed keys are runtime annotations (load's _evidence_dir), not
    # ledger fields; writing them back would make the file drift from every
    # other ticket's ledger.
    strip = {k: v for k, v in data.items() if not str(k).startswith("_")}
    path.write_text(safeyaml.dump(strip), encoding="utf-8")


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def next_id(items: list[dict]) -> str:
    used = {str(i.get("id", "")) for i in items}
    n = 1
    while f"H{n}" in used:
        n += 1
    return f"H{n}"


def find(items: list[dict], hid: str) -> dict | None:
    for item in items:
        if str(item.get("id")) == hid:
            return item
    return None


def _merge_item(fresh: dict, item: dict) -> dict:
    """Put `item` back into whatever the ledger looks like right now.

    A set/blast started from a copy read before the lock. Writing that whole
    copy back would erase anything another process added meanwhile; merging
    only the one entry keeps both.
    """
    fresh.setdefault("items", [])
    for n, existing in enumerate(fresh["items"]):
        if isinstance(existing, dict) and str(existing.get("id")) == str(item.get("id")):
            fresh["items"][n] = item
            return fresh
    fresh["items"].append(item)
    return fresh


def cmd_add(args: argparse.Namespace) -> int:
    path = ledger_path(args.feature, args.repo)
    holder: dict = {}

    def build(data: dict) -> dict:
        # Everything that depends on current state happens inside the lock,
        # id included: two processes reading first would both pick H1.
        data.setdefault("schema_version", 1)
        data.setdefault("feature", args.feature)
        data.setdefault("items", [])
        item = {
            "id": next_id(data["items"]),
            "claim": args.claim,
            "case": args.case or "",
            "evidence": [],
            "repro": "pending",
            "status": "open",
            "blast": {"baseline": [], "guard": []},
            "window": {"from": "", "to": "", "source": ""},
            "impact": "",
            "remedy": "",
            "at": now(),
        }
        data["items"].append(item)
        holder["item"] = item
        return data

    safeyaml.save_locked(path, build)
    item = holder["item"]
    print(f"OK   {item['id']} -> {path}")
    return check(load(path, args.feature), verbose=False)

def cmd_set(args: argparse.Namespace) -> int:
    path = ledger_path(args.feature, args.repo)
    data = load(path, args.feature)
    item = find(data["items"], args.id)
    if item is None:
        print(f"BLOCKED no such hypothesis: {args.id}", file=sys.stderr)
        return 2
    if args.case:
        item["case"] = args.case
    # --claim: 轮间仲裁的目标调整。Only an open item may be re-aimed —
    # re-aiming a proven/disproven/parked one rewrites the evidence chain
    # after the fact. The old claim survives in the note so the audit
    # trail keeps what the evidence was actually gathered against.
    if getattr(args, "claim", None):
        if str(item.get("status", "open")) != "open":
            print(f"BLOCKED {args.id} is {item.get('status')}, not open — "
                  "只有 open 假设可以仲裁改写 claim", file=sys.stderr)
            return 2
        old_claim = str(item.get("claim") or "")
        item["claim"] = args.claim
        prior = str(item.get("note") or "")
        rewrite = f"claim 重写: 原「{old_claim}」→ 新「{args.claim}」"
        item["note"] = f"{prior}; {rewrite}" if prior else rewrite
    if args.evidence:
        item.setdefault("evidence", []).extend(args.evidence)
    if args.repro:
        item["repro"] = args.repro
    if args.status:
        item["status"] = args.status
    if getattr(args, "note", None):
        item["note"] = args.note
    for field in ("impact", "remedy", "sufficiency"):
        val = getattr(args, field, None)
        if val:
            item[field] = val
    if getattr(args, "window", None) or getattr(args, "window_source", None):
        win = item.get("window") if isinstance(item.get("window"), dict) else {}
        if getattr(args, "window", None):
            lo, _, hi = str(args.window).partition("..")
            win["from"], win["to"] = lo.strip(), hi.strip()
        if getattr(args, "window_source", None):
            win["source"] = args.window_source
        item["window"] = win
    item["at"] = now()
    # Re-read under the lock and re-apply, so a concurrent writer's
    # fields are not dropped by this one's stale copy.
    safeyaml.save_locked(path, lambda fresh: _merge_item(fresh, item))
    rc = check(data, verbose=False)
    if rc == 0:
        print(f"OK   {args.id} updated -> {path}")
    else:
        # Saved deliberately: the ledger records the process, including a
        # state whose evidence is still being assembled. The finding printed
        # above says what is missing before it counts as proven.
        print(f"SAVED {args.id} -> {path}(已写入,但未通过检查,见上)", file=sys.stderr)
    return rc


def cmd_list(args: argparse.Namespace) -> int:
    data = load(ledger_path(args.feature, args.repo), args.feature)
    if not data["items"]:
        print("(no hypotheses)")
        return 0
    for item in safeyaml.as_list(data.get("items")):
        if not isinstance(item, dict):
            print(f"(非 mapping 条目,跳过: {item!r})")
            continue
        ev = len(safeyaml.as_list(item.get("evidence")))
        tier = tier_of(safeyaml.as_list(item.get("evidence"))) or "-"
        blast = item.get("blast") if isinstance(item.get("blast"), dict) else {}
        guards = len(safeyaml.as_list(blast.get("guard")))
        print(f"{item.get('id')}  {item.get('status','?'):10} repro={item.get('repro','?'):7} "
              f"evidence={ev}({tier}) guard={guards}  {item.get('claim','')}")
        if item.get("case"):
            print(f"      case: {item['case']}")
    return 0


def kinds_of(evidence: list) -> set[str]:
    """Which independent evidence kinds this item rests on."""
    out: set[str] = set()
    for e in evidence:
        s = str(e)
        for kind, rx in EVIDENCE_KINDS.items():
            if rx.search(s):
                out.add(kind)
    return out


def tier_of(evidence: list) -> str:
    """The strongest tier this evidence reaches, by TIER_ORDER."""
    kinds = kinds_of(evidence)
    best = ""
    for k in TIER_ORDER:
        if k in kinds:
            best = k
    return best


def repl_transcript_missing_receipt(path: str) -> bool:
    """A repl transcript is command evidence only with a runsc receipt beside it."""
    transcript = Path(path)
    if transcript.suffix != ".out" or transcript.parent.name != "repl":
        return False
    receipt = transcript.with_suffix(".receipt")
    if not receipt.is_file():
        return True
    text = receipt.read_text(encoding="utf-8", errors="replace")
    return runsc_probe.RUNTIME_MARK not in text


def _findings(data: dict) -> tuple[list[str], list[str]]:
    """Every check on the ledger, as data — (errors, warns).

    check() prints these for humans; the fanout assessor reads them
    programmatically to decide whether a root-cause round is closed,
    so the findings must not live only on stderr.
    """
    items = safeyaml.as_list(data.get("items"))
    errors: list[str] = []
    warns: list[str] = []

    # Orphan-hypothesis check (2026-12-17, zk instance-list-page-fill): a
    # root-cause round that reasons in side documents while the ledger holds
    # only the first wave's items is exactly the "guessing without evidence"
    # shape. H4–H13 lived in rootcause-*.md and ops.yaml notes; the ledger
    # kept H1–H3, so every machine check — case-before-next, sufficiency,
    # two-sources — silently never ran on the round that mattered. The
    # reference is the ticket's own evidence dir: files named hN-* with no
    # ledger HN are conclusions the checker never saw.
    ledger_ids = {str(i.get("id") or "") for i in items if isinstance(i, dict)}
    feature = str(data.get("feature") or "")

    def _orphan_evidence(evidence_dir: Path | None, feature: str) -> list[str]:
        if evidence_dir is None or not evidence_dir.is_dir() or not feature:
            return []
        found: list[str] = []
        seen: set[str] = set()
        for path in evidence_dir.iterdir():
            m = re.match(r"(?i)^h(\d+)[-_]", path.name)
            if not m:
                continue
            hid = "H" + str(int(m.group(1)))
            if hid in ledger_ids or hid in seen:
                continue
            seen.add(hid)
            found.append(hid)
        return sorted(found, key=lambda h: int(h[1:]))

    ev_dir = None
    if feature and data.get("_evidence_dir"):
        ev_dir = Path(str(data["_evidence_dir"]))

    orphans = _orphan_evidence(ev_dir, feature)
    if orphans:
        errors.append(
            f"evidence-orphaned — 证据目录里有 {','.join(orphans)} 的取证文件,"
            "但假设台账里没有这些条目。旁证在 rootcause-*.md / ops.yaml 里论证,"
            "机检(case-before-next/sufficiency/two-sources)就一条都没跑到 ——"
            "这正是「不看证据瞎猜」的形态。先把台账补齐再下结论")

    for item in items:
        if not isinstance(item, dict):
            errors.append(f"items 里有非 mapping 条目,无法检查: {item!r}")
            continue
        hid = item.get("id", "?")
        status = str(item.get("status", "open"))
        raw_evidence = item.get("evidence")
        evidence = safeyaml.as_list(raw_evidence)
        if raw_evidence and not evidence:
            # A bare string would otherwise iterate character by character
            # and report every letter as a missing path.
            warns.append(f"{hid}: evidence 应是列表,已忽略: {raw_evidence!r}")

        if status == "proven":
            if str(item.get("repro")) != "yes":
                errors.append(f"{hid}: proven-needs-repro — status proven but repro={item.get('repro')}")
            if not evidence:
                errors.append(f"{hid}: proven-needs-evidence — status proven with no evidence path")
            else:
                # 结论要有直接证据支撑: a log says the symptom happened; only
                # code logic says why. Without a file:line the mechanism is
                # still a story.
                tier = tier_of(evidence)
                if tier != "code":
                    errors.append(
                        f"{hid}: proven-needs-code-evidence — 证据最强只到 {tier} "
                        f"({TIER_WHY.get(tier, tier)});根因要有 file:line 级的"
                        "代码逻辑解释机制,否则只是「现象发生过」")
            # 关键判断至少双证据. One signal is 待验证, not proven: a log line
            # and a code path corroborating each other is checkable; either
            # one alone is a story that happens to fit.
            kinds = kinds_of(evidence)
            if len(kinds) < 2:
                errors.append(
                    f"{hid}: proven-needs-two-sources — 证据只有 "
                    f"{'/'.join(sorted(kinds)) or '一类'} 一类。"
                    "关键判断至少要两类**互相印证**的证据(错误日志 × 监控异常、"
                    "代码路径 × 配置变更……);单一信号只能标 open")
            # 调用链必须穿透: a middle service relaying someone else's error
            # is the most common wrong answer in a distributed system.
            claim = str(item.get("claim", ""))
            if not TERMINAL.search(claim) and MIDDLE_ONLY.search(claim):
                warns.append(
                    f"{hid}: root-cause-not-terminal — 根因落在一个中间服务上,"
                    "而它报错往往只是在转述上游的失败。原则上要追到数据库 / 缓存 / "
                    "消息 / 第三方 / 明确的业务输入异常;中间服务不能作为唯一根因。"
                    "确实到底了就在 claim 里写明是哪一类终端原因")
            # 时间窗可追溯: an unsourced window is how unrelated evidence
            # gets swept in.
            win = item.get("window") if isinstance(item.get("window"), dict) else {}
            if (win.get("from") or win.get("to")) and not str(win.get("source") or "").strip():
                errors.append(
                    f"{hid}: window-without-source — 写了时间窗却没写来源。"
                    "时间窗只能来自问题发生时间 / 告警时间 / 数据更新时间,"
                    "随意扩大会把无关证据卷进来")
            # 根因报告三问: 根因是什么 / 影响是什么 / 建议怎么做。
            for field, q in (("impact", "影响是什么(影响范围、异常时间窗、受影响业务或数据)"),
                             ("remedy", "建议怎么做(修复建议、验证方式、回滚或止损动作)")):
                if not str(item.get(field) or "").strip():
                    errors.append(
                        f"{hid}: report-missing-{field} — 根因报告要先回答三问,"
                        f"缺「{q}」。只说根因是什么,拿到它的人不知道下一步做什么")
            # 影响范围: a proven root cause is about to be fixed. Without a
            # guard case, nobody knows whether the fix broke a neighbour.
            blast = item.get("blast") if isinstance(item.get("blast"), dict) else {}
            if not safeyaml.as_list(blast.get("guard")):
                errors.append(
                    f"{hid}: proven-needs-blast-radius — 没有 blast.guard 用例。"
                    "evidence.md 第 4 步要三类用例,影响范围那一类最常被跳过,"
                    "而它正是挡住「修一个坏三个」的那一类。"
                    f"用 hypothesis.py blast --id {hid} --guard <case> 记上")
            # 证据充分性: evidence that fits the claim is not yet evidence
            # that excludes the siblings. "proven" answers the alternatives
            # too, so it has to say which ones the evidence closes and what
            # would still be missing — otherwise the next reader cannot
            # tell a closed case from a plausible one.
            if not str(item.get("sufficiency") or "").strip():
                errors.append(
                    f"{hid}: proven-needs-sufficiency — 没写证据充分性。"
                    "与结论不矛盾 ≠ 别的解释已排除:写 --sufficiency 说明"
                    "现有证据排除了哪些相邻猜想、还缺什么才敢下这个结论;"
                    "排除不了的退回 open,不要标 proven")
        for path in evidence:
            # Non-path evidence kinds (commit ids, artifact verdicts,
            # monitoring pointers) are matched by their EVIDENCE_KINDS
            # regex, not by existing on disk; warning about them as missing
            # files teaches agents to stop writing them down.
            s = str(path)
            if Path(s).exists():
                if repl_transcript_missing_receipt(s):
                    errors.append(
                        f"{hid}: repl-transcript-without-runsc-receipt — "
                        f"{path} 是 repl transcript,旁边没有 {runsc_probe.RUNTIME_MARK} 的回执。"
                        "根因命令证据必须来自 runsc;没有回执就不能把这段输出当成证据"
                    )
                continue
            if not kinds_of([s]) - {"repro"}:
                warns.append(f"{hid}: evidence path not found: {path}")

    # 排除也要举证. A ruled-out candidate with no reason sends the next
    # round down the same path — the record exists to stop exactly that.
    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("status")) == "disproven":
            why = str(item.get("note") or "").strip()
            ev = safeyaml.as_list(item.get("evidence"))
            if not why and not ev:
                errors.append(
                    f"{item.get('id')}: disproven-needs-proof — 标了已排除但没有依据。"
                    "排除也要举证:写 --note 说明怎么排除的,或挂上证据路径。"
                    "没有依据的排除,下一轮会重走这条路")

    # 穷举候选: 「论证可能引起问题的所有原因」. One proven item with no
    # disproven siblings means either nothing else was considered, or the
    # alternatives were dismissed without record.
    proven_ids = [str(i.get("id")) for i in items
                  if isinstance(i, dict) and str(i.get("status")) == "proven"]
    disproven = [i for i in items if isinstance(i, dict) and str(i.get("status")) == "disproven"]
    if proven_ids and not disproven and len(items) == 1:
        warns.append(
            f"{proven_ids[0]}: 只有一条假设且直接证成,没有任何被排除的候选 —— "
            "第一个猜想恰好就是根因是可能的,但更常见的是别的可能性从未被写下来。"
            "把考虑过又排除的原因记成 disproven,它们是证据链的一部分")

    # Orphan evidence: the round reasoned outside the ledger (see the
    # comment at the top of check()). The evidence dir is the ticket's own
    # hand — files named hN-* whose HN has no ledger row mean conclusions
    # the checks above never saw. FAIL, not WARN: the ledger is the one
    # place these checks run, and a bypassed ledger is the guessing shape.
    orphans = _orphan_evidence(ev_dir, feature)
    if orphans:
        errors.append(
            f"evidence-orphaned — 证据目录里有 {','.join(orphans)} 的取证文件,"
            "但假设台账里没有这些条目。旁证在 rootcause-*.md / ops.yaml 里论证,"
            "机检(case-before-next/sufficiency/two-sources)就一条都没跑到 ——"
            "这正是「不看证据瞎猜」的形态。先把台账补齐再下结论")

    # data-symptom-probe-first (2026-12-17 zk 教训): a symptom about wrong
    # data (list counts, missing rows) got an hour of mechanism reasoning
    # before anyone made the one direct call that settled it. When the
    # phenomenon reads as a data problem and the FIRST hypothesis carries no
    # probe evidence (a request/response, a query output), the round is
    # reasoning before measuring. WARN, not FAIL: the probe is usually the
    # right H1 but a code-reading H1 is legitimate when the data path is
    # unreachable from here. 人总结的方法：不清楚问题先复现——复现那一发
    # 就是这里要的实测证据。
    first = next((i for i in items if isinstance(i, dict) and i.get("id")), None)
    if first is not None:
        phenomenon = " ".join(str(i.get("claim", "")) for i in items[:3])
        if DATA_SYMPTOM.search(phenomenon):
            ev0 = [str(e) for e in safeyaml.as_list(first.get("evidence"))]
            if ev0 and not any(PROBE_EVIDENCE.search(e) for e in ev0):
                warns.append(
                    f"{first.get('id')}: data-symptom-probe-first — 现象是数据问题"
                    f"(列表/数字/缺失),但第一条假设的证据里没有一次直接实测"
                    "(请求/响应、SQL、查询输出)。不清楚问题先复现:先打一发出"
                    "数据面的请求拿到事实基线,再立机制假设 —— zk 票上这一发"
                    "SQL 就是结案的一发,之前的机制推理全是绕路")

    # case-before-next: an open hypothesis with no case, while later ones exist.
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        if str(item.get("status", "open")) == "open" and not str(item.get("case", "")).strip():
            if i < len(items) - 1:
                errors.append(
                    f"{item.get('id','?')}: case-before-next — still open with no case, "
                    f"but {len(items) - i - 1} later hypothesis(es) were added"
                )

    # parked-needs-note: parked means「现在不验、留了理由、下轮可捡回」— it
    # differs from disproven (ruled out) precisely by carrying a reason to
    # pick it back up. A parked item without a note is an indefinite hang
    # wearing a state name.
    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("status")) == "parked" and not str(item.get("note") or "").strip():
            errors.append(
                f"{item.get('id')}: parked-needs-note — parked 必须写 note 说明"
                "为什么现在不验、什么条件下捡回;没写理由的 parked 是无限期挂起。"
                "已排除的用 disproven,不要用 parked 冒充")

    # proven 与 parked 并存时,sufficiency 必须点名 parked 未排除 — otherwise
    # a closed case reads as closed while a candidate was quietly shelved.
    # WARN, not FAIL: parked with a note is a legitimate deferral; the
    # sufficiency text just has to admit it.
    parked_ids = [str(i.get("id")) for i in items
                  if isinstance(i, dict) and str(i.get("status")) == "parked"]
    if proven_ids and parked_ids:
        for pid in proven_ids:
            proven_item = next(
                (i for i in items if isinstance(i, dict) and str(i.get("id")) == pid), None)
            if proven_item is None:
                continue
            sufficiency = str(proven_item.get("sufficiency") or "")
            unmentioned = [p for p in parked_ids if p not in sufficiency]
            if unmentioned:
                warns.append(
                    f"{pid}: sufficiency-parked-unmentioned — 有 parked 条目"
                    f"({','.join(unmentioned)})未在 sufficiency 里点名。"
                    "proven 声称候选已收口,parked 的候选要么被 sufficiency 提及"
                    "(说明为什么可以不排除),要么先别标 proven")

    return errors, warns


def check(data: dict, verbose: bool = True) -> int:
    errors, warns = _findings(data)
    items = safeyaml.as_list(data.get("items"))

    for warn in warns:
        print("WARN " + warn, file=sys.stderr)
    if errors:
        for err in errors:
            print("FAIL " + err, file=sys.stderr)
        return 1
    if verbose:
        proven = sum(1 for i in items if isinstance(i, dict) and i.get("status") == "proven")
        disproven = sum(1 for i in items if isinstance(i, dict) and i.get("status") == "disproven")
        print(f"hypothesis PASS {len(items)} items ({proven} proven, {disproven} disproven)")
    return 0


def cmd_candidates(args: argparse.Namespace) -> int:
    """What was considered, and what is ruled out. The ruled-out ones matter."""
    data = load(ledger_path(args.feature, args.repo), args.feature)
    items = [i for i in safeyaml.as_list(data.get("items")) if isinstance(i, dict)]
    if not items:
        print("(还没有候选原因)")
        print("排障要「推导并论证可能引起问题的所有原因」——")
        print("先把想到的都 add 进来,再逐个证成或排除。")
        return 0

    by_status: dict[str, list[dict]] = {}
    for i in items:
        by_status.setdefault(str(i.get("status", "open")), []).append(i)

    print(f"# 候选原因  {args.feature}   共 {len(items)} 条")
    print()
    for status, label in (("proven", "已证成"), ("open", "待验"),
                          ("parked", "已挂起"), ("disproven", "已排除")):
        group = by_status.get(status, [])
        if not group:
            continue
        print(f"## {label}  ({len(group)})")
        for i in group:
            tier = tier_of(safeyaml.as_list(i.get("evidence"))) or "-"
            print(f"  {i.get('id')}  [{tier}]  {i.get('claim','')}")
            if status == "disproven":
                # Why it was ruled out is the part that stops the next round
                # from walking the same path.
                why = str(i.get("note") or i.get("case") or "")
                if why:
                    print(f"       排除依据: {why[:70]}")
                else:
                    print("       排除依据: (空)—— 写上它,否则下一轮会重走这条路")
        print()

    if not by_status.get("disproven"):
        print("**没有任何被排除的候选。** 这不一定错,但值得问一句:")
        print("别的可能性是真的考虑过并排除了,还是从没写下来?")
        print()
    return 0


def cmd_blast(args: argparse.Namespace) -> int:
    """Record the cases that prove a fix stayed inside its blast radius."""
    path = ledger_path(args.feature, args.repo)
    data = load(path, args.feature)
    item = find(safeyaml.as_list(data.get("items")), args.id)
    if item is None:
        print(f"BLOCKED no such hypothesis: {args.id}", file=sys.stderr)
        return 2
    blast = item.get("blast") if isinstance(item.get("blast"), dict) else {}
    blast.setdefault("baseline", [])
    blast.setdefault("guard", [])
    for c in args.baseline or []:
        if c not in blast["baseline"]:
            blast["baseline"].append(c)
    for c in args.guard or []:
        if c not in blast["guard"]:
            blast["guard"].append(c)
    if args.note:
        blast["note"] = args.note
    item["blast"] = blast
    item["at"] = now()
    # Re-read under the lock and re-apply, so a concurrent writer's
    # fields are not dropped by this one's stale copy.
    safeyaml.save_locked(path, lambda fresh: _merge_item(fresh, item))

    print(f"OK   {args.id} blast -> {path}")
    print(f"  baseline(修复前的现状,用来对照): {len(blast['baseline'])} 条")
    print(f"  guard(不该变的路径,修复后必须仍绿): {len(blast['guard'])} 条")
    if not blast["guard"]:
        print()
        print("HINT guard 还是空的。evidence.md 第 4 步的三类用例里,")
        print("     「影响范围:不该变的路径保持原行为」最常被跳过 ——")
        print("     而它正是挡住「修一个坏三个」的那一类。")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    return check(load(ledger_path(args.feature, args.repo), args.feature))


# ---------------------------------------------------------------------------
# alert-ingest: parse the alert text, drop an ops.yaml skeleton, pre-probe.


# The four facts an alert ticket needs before any reasoning: app, time
# window, level, object/metric. parse_alert only recognises what the alert
# text itself spells out — an unparseable field is None and becomes
# <待补> with a WARN at write time. Never guess a value the text did not
# carry: a guessed app name sends every later query at the wrong target
# (the exact 403-misjudged shape the postmortem recorded).
_ALERT_TS = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
_ALERT_APP = re.compile(
    r"(?:应用[】\]:]?\s*|app_name=)([\w.-]+)"
)
_ALERT_LEVEL = re.compile(r"(P[012]|警告|报警)")
_ALERT_METRIC = re.compile(r"(?:监控项|关键词)[】\]:]?\s*(\S+)")
_ALERT_OWNER = re.compile(r"负责人[】\]:]?\s*([\w一-鿿]+)(?:[（(](\w+)[）)])?")
_ALERT_IP = re.compile(r"(\d+\.\d+\.\d+\.\d+)")
# 相对窗（「60秒内出现9次」）记 duration 备注：窗口是相对的，绝对时刻要人补。
_ALERT_DURATION = re.compile(r"(\d+\s*[秒分时内]*(?:内出现|内发生|内累计)\s*\d+\s*次)")
_ALERT_FIRST_TS = re.compile(r"首次触发时间[】\]:]?\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
_ALERT_THIS_TS = re.compile(r"本次触发时间[】\]:]?\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
_ALERT_CLUSTER = re.compile(r"(?:【集群】\s*(\S+)|cluster=(\S+))")


def parse_alert(text: str) -> dict:
    """Four facts from the alert原文. Pure; every field is the parsed value
    or None — the caller turns None into <待补> + WARN, never a guess."""
    first = _ALERT_FIRST_TS.search(text)
    this = _ALERT_THIS_TS.search(text)
    any_ts = _ALERT_TS.search(text)
    m_app = _ALERT_APP.search(text)
    m_level = _ALERT_LEVEL.search(text)
    m_metric = _ALERT_METRIC.search(text)
    m_owner = _ALERT_OWNER.search(text)
    m_cluster = _ALERT_CLUSTER.search(text)
    m_dur = _ALERT_DURATION.search(text)
    # 集群/通道线索：显式【集群】/cluster=，或原文里的通道标识本身。
    channel = None
    if m_cluster:
        channel = m_cluster.group(1) or m_cluster.group(2)
    elif re.search(r"tpaas\S*", text):
        channel = "tpaas"
    elif re.search(r"\bstdout\b", text):
        channel = "stdout"
    return {
        "app": m_app.group(1) if m_app else None,
        # 首次触发时间 > 本次触发时间 > 任意行首时间戳——都不在则 None。
        "notified_at": (first or this or any_ts).group(1) if (first or this or any_ts) else None,
        "level": m_level.group(1) if m_level else None,
        "metric": m_metric.group(1) if m_metric else None,
        "owner": m_owner.group(1) if m_owner else None,
        "owner_pin": m_owner.group(2) if m_owner else None,
        "ips": sorted(set(_ALERT_IP.findall(text))),
        "cluster": channel,
        "duration_note": m_dur.group(1) if m_dur else None,
        "content": text,
    }


def _alert_name(parsed: dict) -> str:
    """告警名：监控项/关键词优先，退回 级别+应用，再退回 待补。"""
    if parsed.get("metric"):
        return parsed["metric"]
    if parsed.get("level") and parsed.get("app"):
        return "%s/%s" % (parsed["level"], parsed["app"])
    return "<待补>"


def _placeholder(value: str | None, field: str, warns: list[str]) -> str:
    """None -> <待补> + WARN；有值原样返回。"""
    if value is None or str(value).strip() == "":
        warns.append("alert 解析不出 %s，已写 <待补>（只认原文不猜）" % field)
        return "<待补>"
    return str(value)


def _probe_lines(app: str) -> list[str]:
    """obs-probe 的结论行，直接引用探测输出（import 纯函数通道，不 shell out）。

    无 token / MCP 不可达时探测本身就是 BLOCKED——那也是 observable 的事实
    （「探测未成」），照样写进 observable，不猜结论。
    """
    try:
        # obs-probe.py 带连字符，按路径加载（与 lean-review 同款手法），
        # 不依赖它被 import 化改名。
        spec = importlib.util.spec_from_file_location(
            "obs_probe", Path(__file__).resolve().parent / "obs-probe.py")
        obs_probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(obs_probe)
    except (ImportError, AttributeError, OSError):
        return ["obs-probe 脚本不可 import，探测未做（不猜结论）"]
    end = dt.datetime.now().replace(second=0, microsecond=0)
    start = end - dt.timedelta(hours=1)
    token, _source = obs_probe.load_token()
    if not token:
        return ["obs-probe BLOCKED 无 token（DIGGER_TOKEN 或 ~/.claude.json），探测未做"]
    rows: list[dict] = []
    ms_lo, ms_hi = obs_probe.to_epoch_ms(start), obs_probe.to_epoch_ms(end)

    def record(probe_name: str, verdict: str, detail: str) -> None:
        rows.append("%s %s %s" % (verdict, probe_name, detail))

    payload, status, raw = obs_probe.mcp_call(
        "AIQueryAppIpListTool", {"appName": app}, token, req_id=1)
    if payload is None and status is None:
        return ["obs-probe BLOCKED MCP 不可达（%s）" % raw[:120]]
    if obs_probe.is_authz_denied(status, raw):
        record("instance-list", "GAP",
               "授权缺口（custom auth check failed，找平台方给账号开该域权限）")
    else:
        is_err, text, parsed = obs_probe.parse_tool_result(payload or {})
        count = obs_probe.instance_count(parsed) if parsed is not None else None
        if count == 0:
            record("instance-list", "GAP", "无采集（实例列表空）")
        elif count is None:
            record("instance-list", "FACT", "实例列表非标准结构: %s" % text[:120])
        else:
            record("instance-list", "PASS", "%d 实例" % count)
    for i, channel in enumerate(("app", "jdoscn")):
        payload, status, raw = obs_probe.mcp_call(
            "AIErrorLogStatTool",
            {"appName": app, "productName": channel,
             "startTime": ms_lo, "endTime": ms_hi},
            token, req_id=2 + i)
        if payload is None and status is None:
            return rows + ["obs-probe BLOCKED MCP 不可达（%s）" % raw[:120]]
        if obs_probe.is_authz_denied(status, raw):
            record("window-stat(%s)" % channel, "GAP",
                   "授权缺口（custom auth check failed，找平台方给账号开该域权限）")
            continue
        is_err, text, parsed = obs_probe.parse_tool_result(payload or {})
        total = obs_probe.window_total(parsed)
        if total is None:
            record("window-stat(%s)" % channel, "FACT",
                   "窗口统计非标准结构: %s" % text[:120])
        elif total > 0:
            record("window-stat(%s)" % channel, "PASS", "有日志数据（total=%d）" % total)
        else:
            record("window-stat(%s)" % channel, "FACT", "total=0（配合实例列表判断）")
    return rows


def cmd_alert_ingest(args: argparse.Namespace) -> int:
    """Parse the alert text, drop/merge an ops.yaml skeleton, pre-probe.

    只认原文不猜：解析不出的四要素写 <待补> 并 WARN，退出码仍是 0——
    骨架落盘本身就是这一步的产出。2 只留给缺参数/文件不可读。
    """
    if args.alert_file:
        try:
            alert_text = Path(args.alert_file).read_text(encoding="utf-8")
        except OSError as exc:
            print(f"BLOCKED --alert-file 不可读: {exc}", file=sys.stderr)
            return 2
    elif args.alert_text:
        alert_text = args.alert_text
    else:
        print("BLOCKED 需要 --alert-text 或 --alert-file", file=sys.stderr)
        return 2

    parsed = parse_alert(alert_text)
    warns: list[str] = []
    app = _placeholder(parsed["app"], "应用名", warns)
    notified = _placeholder(parsed["notified_at"], "时间窗", warns)
    level = _placeholder(parsed["level"], "级别", warns)
    metric = _placeholder(parsed["metric"], "对象/指标", warns)
    owner = _placeholder(parsed["owner"], "负责人", warns)
    cluster = parsed["cluster"] or ""

    # -- 可观察物：告警原文 + 探测结论。探测只在应用名解析出来时跑。
    if parsed["app"]:
        probe_rows = _probe_lines(parsed["app"])
    else:
        probe_rows = ["<待补应用名>（解析不出应用名，探测未做，不猜）"]
        warns.append("应用名解析不出，obs-probe 探测跳过")
    observable = "告警原文: %s" % _alert_name(parsed)
    if parsed.get("duration_note"):
        observable += "；相对窗: %s（绝对时刻待补）" % parsed["duration_note"]
    if parsed["ips"]:
        observable += "；IP: %s" % ",".join(parsed["ips"])
    if cluster:
        observable += "；集群/通道: %s" % cluster
    observable += "\nobs-probe 探测:\n" + "\n".join("  " + r for r in probe_rows)

    phenomenon = "应用 %s %s %s（%s 通知）" % (app, level, metric, notified)

    # -- 落 ops.yaml 骨架（幂等：已存在只合并 alert 块与 observable 探测结论）。
    repo = (args.repo or Path.cwd()).resolve()
    ops_path = doc_home.intermediate(repo, args.feature, "ops.yaml")
    existed = ops_path.is_file()
    old = safeyaml.mapping(ops_path) or {} if existed else {}

    def build_ops(data: dict) -> dict:
        if not existed:
            data = {
                "schema_version": 1,
                "feature": args.feature,
                "kind": args.kind,
                "status": "classified",
                "phenomenon": phenomenon,
                "env": "<待补>",
                "artifact": "<待补>",
                "alert": {
                    "name": _alert_name(parsed),
                    "content": alert_text.strip(),
                    "notified_at": notified,
                },
                # handoff 按产品惯例留空引号（kind=runtime 交产品 Skill 时人补）
                "handoff": "",
                "resolved": False,
                "by": "",
                "pending_eyes": [],
            }
        else:
            # 幂等：不覆盖人写的 phenomenon/env；只合并 alert 块与 observable。
            if not isinstance(data.get("alert"), dict):
                data["alert"] = {}
            data["alert"]["name"] = _alert_name(parsed)
            data["alert"]["content"] = alert_text.strip()
            data["alert"]["notified_at"] = notified
            if "pending_eyes" not in data:
                data["pending_eyes"] = []
        data["observable"] = observable
        return data

    safeyaml.save_locked(ops_path, build_ops)
    written = [str(ops_path)]

    # -- 降级三件骨架：探测 GAP -> 自动 add 一条 open 假设（只 add 一条）。
    if any(row.startswith("GAP") for row in probe_rows):
        summary = "应用 %s %s %s——待论证(降级骨架:观测域零数据)" % (app, level, metric)
        path = ledger_path(args.feature, args.repo)

        def build_hyp(data: dict) -> dict:
            # 幂等：本轮已立过降级骨架就不再 add 第二条。
            if any(isinstance(i, dict) and "降级骨架:观测域零数据" in str(i.get("claim", ""))
                   for i in safeyaml.as_list(data.get("items"))):
                return data
            data.setdefault("schema_version", 1)
            data.setdefault("feature", args.feature)
            data.setdefault("items", [])
            data["items"].append({
                "id": next_id(safeyaml.as_list(data["items"])),
                "claim": summary,
                "case": "<待补判定眼>",
                "evidence": [],
                "repro": "pending",
                "status": "open",
                "blast": {"baseline": [], "guard": []},
                "window": {"from": "", "to": "", "source": ""},
                "impact": "",
                "remedy": "",
                "at": now(),
            })
            return data

        safeyaml.save_locked(path, build_hyp)
        written.append(str(path))

    for w in warns:
        print("WARN " + w, file=sys.stderr)
    print("OK   ops.yaml skeleton%s -> %s" % (" merged" if existed else "", ops_path))
    if len(written) > 1:
        print("OK   degraded-round hypothesis -> %s" % written[1])
    print("NEXT: 判定眼写进 ops.yaml pending_eyes; 深查委派 idev-ops")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, help="product checkout (default: cwd)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("add", help="add a hypothesis")
    p.add_argument("--feature", required=True)
    p.add_argument("--claim", required=True)
    p.add_argument("--case", help="the runnable case that would prove or disprove it")
    p.set_defaults(fn=cmd_add)

    p = sub.add_parser("set", help="update a hypothesis")
    p.add_argument("--feature", required=True)
    p.add_argument("--id", required=True)
    p.add_argument("--claim", help="轮间仲裁的目标调整:重写 claim(仅 open 可改,旧 claim 自动存进 note)")
    p.add_argument("--case")
    p.add_argument("--evidence", action="append", help="repeatable")
    p.add_argument("--repro", choices=REPRO)
    p.add_argument("--status", choices=STATUS)
    p.add_argument("--note", help="disproven 时写排除依据,否则下一轮会重走这条路")
    p.add_argument("--impact", help="影响范围 / 异常时间窗 / 受影响业务(根因报告三问之二)")
    p.add_argument("--remedy", help="修复建议 / 验证方式 / 回滚动作(根因报告三问之三)")
    p.add_argument("--sufficiency", help="现有证据排除了哪些相邻猜想、还缺什么(证据充分性)")
    p.add_argument("--window", help="时间窗,格式 <from>..<to>")
    p.add_argument("--window-source", help="时间窗来自哪:问题发生 / 告警 / 数据更新时间")
    p.set_defaults(fn=cmd_set)

    p = sub.add_parser("list", help="list hypotheses")
    p.add_argument("--feature", required=True)
    p.set_defaults(fn=cmd_list)

    p = sub.add_parser("candidates", help="what was considered and what is ruled out")
    p.add_argument("--feature", required=True)
    p.set_defaults(fn=cmd_candidates)

    p = sub.add_parser("blast", help="record the blast-radius cases for a hypothesis")
    p.add_argument("--feature", required=True)
    p.add_argument("--id", required=True)
    p.add_argument("--baseline", action="append", help="修复前的现状用例(可重复)")
    p.add_argument("--guard", action="append", help="不该变的路径,修复后必须仍绿(可重复)")
    p.add_argument("--note")
    p.set_defaults(fn=cmd_blast)

    p = sub.add_parser("check", help="exit 1 on a finding")
    p.add_argument("--feature", required=True)
    p.set_defaults(fn=cmd_check)

    p = sub.add_parser(
        "alert-ingest",
        help="parse alert text, drop an ops.yaml skeleton, pre-probe (只认原文不猜)")
    p.add_argument("--feature", required=True)
    p.add_argument("--alert-text", help="告警原文（与 --alert-file 二选一）")
    p.add_argument("--alert-file", help="告警原文文件路径（与 --alert-text 二选一）")
    p.add_argument("--kind", default="runtime",
                   choices=["onboard", "runtime", "feature", "patrol", "unknown"],
                   help="ops.yaml kind（默认 runtime）")
    p.set_defaults(fn=cmd_alert_ingest)

    args = parser.parse_args()
    if args.repo is None and os.environ.get("IDEV_PRODUCT_REPO"):
        args.repo = Path(os.environ["IDEV_PRODUCT_REPO"])
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
