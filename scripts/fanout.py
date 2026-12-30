#!/usr/bin/env python3
"""On-demand split for self-test, case design, case execution, review, root cause, and disjoint code edits.

The conductor asks this before delegating those activities. Fewer than two
independent shards, overlapping writes, or a shared Maven module that has
not opted in stay one agent. A FANOUT wave is still one workflow step and
one run: each agent writes only its own shard file, and the conductor
merges before record. Shards complement each other. Another shard's
conclusion is not evidence, and the first shard to finish does not cancel
the rest. When those shard files are already on disk, assess
prints MERGE and does not ask for another agent.

    fanout.py assess --feature F --activity plan|run|selftest|rootcause|report|code|fix
    fanout.py merge  --feature F --activity plan|run|selftest|rootcause|report|code|fix

assess writes verify/fanout-<activity>.yaml so merge can see the wave and
can refuse a plan.yaml or hypotheses.yaml that an agent touched.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import fingerprint  # noqa: E402
import kind_agents  # noqa: E402
import safeyaml  # noqa: E402

sys.path.insert(0, str(kind_agents.kernel_root() / "scripts" / "lib"))
try:
    import doc_home  # noqa: E402
except ImportError:
    print(f"BLOCKED cannot import doc_home from {kind_agents.kernel_root()}; set IDEV_ROOT", file=sys.stderr)
    raise SystemExit(2) from None

import hypothesis  # noqa: E402

ACTIVITIES = ("plan", "run", "selftest", "rootcause", "report", "code", "fix")
AGENTS = {
    "plan": "idev-verifier",
    "run": "idev-verifier",
    "selftest": "idev-verifier",
    "rootcause": "idev-ops",
    "report": "idev-reviewer",
    "code": "idev-coder",
    "fix": "idev-coder",
}
# The four states an I* heading carries (review.example.md): 待签收 when the
# report lands, 已签收 once a person nods, 已解决 once review.fix cleared it
# and verify is green, 已驳回 when a person rules it out (with a why).
SIGNED_FINDING = re.compile(r"(?m)^### (I\d+) (?:已签收|已解决)\b")
PLAN_FINDING = re.compile(r"(?m)^### (I\d+) (?:已签收|待签收)\b")
# 已解决 findings are already cleared — they count for neither a re-split
# (the work is done) nor a pending fix. 已驳回 likewise, and it carries its
# own reason line instead.
SOURCE_EXT = {".java", ".vue", ".js", ".jsx", ".ts", ".tsx", ".yml", ".yaml", ".xml"}
SKIP_DIR = {"target", "node_modules", "dist", ".git", "generatedverify"}
DEFAULT_CAP = 4
MAX_CAP = 8
SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
CASE_STATUS = ("PASS", "FAIL", "UNPROVEN")
HYPO_STATUS = ("open", "proven", "disproven", "parked")
# 轮数硬顶。A root-cause wave loop that never converges must stop somewhere
# and ask the person — round cap 3 is that somewhere (agents.md 轮循环协议).
MAX_ROOTCAUSE_ROUNDS = 3


def task_of(feature: str, repo: Path | None) -> Path:
    base = (repo or Path.cwd()).resolve()
    return doc_home.homes(base, feature)["task"]


def base_of(feature: str, activity: str, repo: Path | None) -> Path:
    """Review and root-cause shards live in the work directory, not the deliverable ticket."""
    base = (repo or Path.cwd()).resolve()
    found = doc_home.homes(base, feature)
    if activity in doc_home.PROCESS_ACTIVITIES:
        return found["work"]
    return found["task"]


def manifest_path(task: Path, activity: str) -> Path:
    return task / "verify" / f"fanout-{activity}.yaml"


def shard_path(activity: str, shard_id: str) -> str:
    return f"verify/shards/{activity}-{shard_id}.yaml"


def evidence_dir(case_id: str) -> str:
    return f"verify/evidence/{case_id}/"


def _slug(value: object) -> str:
    text = str(value or "").strip()
    if SLUG.fullmatch(text) is None or ".." in text:
        return ""
    return text


def _load(path: Path) -> dict:
    if not path.is_file():
        return {}
    data = safeyaml.mapping(path)
    return data or {}


def _fingerprint(path: Path) -> str:
    if not path.is_file():
        return ""
    # Full 64 chars: fanout gate cards diff these against each other.
    return fingerprint.file_sha256(path)


def _accepted(case: dict) -> bool:
    value = case.get("accepted")
    return value is True or value == "true"


def _overlap(left: str, right: str) -> bool:
    if left == right:
        return True
    a, b = left.rstrip("/") + "/", right.rstrip("/") + "/"
    return a.startswith(b) or b.startswith(a)


def _writes_ok(shards: list[dict]) -> bool:
    owned: list[str] = []
    for shard in shards:
        for path in shard["writes"]:
            for prior in owned:
                if _overlap(prior, path):
                    return False
            owned.append(path)
    return True


def _cap_wave(shards: list[dict], cap: int) -> tuple[list[dict], list[dict]]:
    if cap < 1:
        cap = 1
    return shards[:cap], shards[cap:]


def _serial(activity: str, reason: str, hint: str = "") -> dict:
    return {
        "schema_version": 1,
        "decision": "SERIAL",
        "activity": activity,
        "reason": reason,
        "hint": hint,
        "cap": 0,
        "shards": [],
        "queued": [],
        "prep": [],
        "guards": {},
    }


def _fanout(activity: str, shards: list[dict], queued: list[dict], prep: list[str], cap: int, hint: str, guards: dict) -> dict:
    return {
        "schema_version": 1,
        "decision": "FANOUT",
        "activity": activity,
        "reason": "",
        "hint": hint,
        "cap": cap,
        "shards": shards,
        "queued": queued,
        "prep": prep,
        "guards": guards,
    }


def _finish(activity: str, shards: list[dict], cap: int, hint: str, guards: dict, serial_reason: str) -> dict:
    if len(shards) < 2 or not _writes_ok(shards):
        reason = serial_reason if len(shards) < 2 else "shard writes overlap"
        return _serial(activity, reason, hint)
    launched, queued = _cap_wave(shards, cap)
    if len(launched) < 2:
        return _serial(activity, f"cap {cap} leaves one shard", hint)
    return _fanout(activity, launched, queued, [], cap, hint, guards)


def _launch(activity: str, pending: list[dict], drafted: list[dict], cap: int, guards: dict, serial_reason: str) -> dict:
    """Keep drafts that are already on disk in the manifest the merge reads.

    A later assess used to keep only the shards that still had no file.
    Merge would then drop the ones that had finished. A wave whose files are
    all present is MERGE: the conductor must not delegate an agent that
    rewrites the ledger.
    """
    if not pending and drafted:
        result = _fanout(activity, drafted, [], [], max(len(drafted), 1), "", guards)
        result["resume"] = "merge"
        return result
    if len(pending) == 1 and drafted:
        result = _fanout(activity, drafted + pending, [], [], len(drafted) + 1, "", guards)
        result["pending_ids"] = [pending[0]["id"]]
        return result
    if len(pending) < 2:
        return _serial(activity, serial_reason)
    result = _finish(activity, pending, cap, "", guards, serial_reason)
    if result["decision"] != "FANOUT" or not drafted:
        return result
    launched = [shard["id"] for shard in result["shards"]]
    result["shards"] = drafted + result["shards"]
    result["pending_ids"] = launched
    return result


def _intent_rows(arch: dict) -> list[dict]:
    rows = []
    for row in safeyaml.as_list(arch.get("case_intents")):
        if isinstance(row, dict) and row.get("id"):
            rows.append(row)
    return rows


def _triple(row: dict) -> tuple[str, str, str]:
    return (
        str(row.get("slice_id") or ""),
        str(row.get("baseline_item_id") or ""),
        str(row.get("dimension") or ""),
    )


def _uncovered(intents: list[dict], cases: list[dict]) -> list[dict]:
    pool = [row for row in cases if isinstance(row, dict)]
    used = [False] * len(pool)
    open_rows = []
    for intent in intents:
        key = _triple(intent)
        hit = None
        for i, case in enumerate(pool):
            if not used[i] and _triple(case) == key:
                hit = i
                break
        if hit is None:
            open_rows.append(intent)
        else:
            used[hit] = True
    return open_rows


def _review_path(task: Path) -> Path:
    """Signed review text. A product ticket keeps it in the work directory."""
    direct = task / "review.md"
    if direct.is_file() or task.parent.name != "task":
        return direct
    return doc_home.intermediate(task.parent.parent, task.name, "review.md")


def _finding_ids(task: Path, pattern: re.Pattern) -> list[str]:
    path = _review_path(task)
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    found: list[str] = []
    seen: set[str] = set()
    for match in pattern.finditer(text):
        sid = match.group(1)
        if sid in seen or not _slug(sid):
            continue
        seen.add(sid)
        found.append(sid)
    return found


def _signed_findings(task: Path) -> list[str]:
    """Headings already marked 已签收. That ledger is not regenerated."""
    return _finding_ids(task, SIGNED_FINDING)


def _plan_findings(task: Path) -> list[str]:
    """Every I* heading. 待签收 is the report status, not a person gate."""
    return _finding_ids(task, PLAN_FINDING)


def _covers_finding(case: dict, finding: str) -> bool:
    if str(case.get("finding") or "") == finding:
        return True
    cid = str(case.get("id") or "")
    return re.search(rf"(?i)(?:^|[-_]){re.escape(finding)}(?:$|[-_])", cid) is not None


def _assess_plan_findings(task: Path, cap: int) -> dict:
    """Split a fresh plan by I* headings.

    case_intents are an output of this step, so a review ticket that has
    not drafted them yet would otherwise stay one agent forever.
    """
    findings = _plan_findings(task)
    if len(findings) < 2:
        return _serial("plan", "fewer than two case_intents")
    plan_path = task / "verify" / "plan.yaml"
    cases = [row for row in safeyaml.as_list(_load(plan_path).get("cases")) if isinstance(row, dict)]
    uncovered = [sid for sid in findings if not any(_covers_finding(case, sid) for case in cases)]
    if not uncovered:
        return _serial("plan", "signed findings already have cases; record the step, do not delegate")
    shards = []
    for sid in uncovered:
        check_dir = f"verify/checks/{sid}/"
        shards.append({
            "id": sid,
            "agent": AGENTS["plan"],
            "writes": [shard_path("plan", sid), check_dir],
            "scope": (
                f"signed finding {sid}; draft one or more selftest cases in the shard file; "
                f"each case has finding: {sid} and a slug id; list the product files it names under paths; "
                f"check scripts go under {check_dir}; "
                "do not write plan.yaml, arch.yaml, or review.md; do not set accepted"
            ),
            "units": [sid],
            "finding": sid,
            "intent": {
                "id": sid,
                "finding": sid,
                "slice_id": "",
                "baseline_item_id": "",
                "dimension": "",
            },
        })
    drafted, pending = _drafts(task, shards)
    return _launch(
        "plan", pending, drafted, cap,
        {
            "verify/plan.yaml": _fingerprint(plan_path),
            "arch.yaml": _fingerprint(task / "arch.yaml"),
            "review.md": _fingerprint(_review_path(task)),
        },
        "fewer than two signed findings still need a case",
    )


def assess_plan(task: Path, cap: int) -> dict:
    arch = _load(task / "arch.yaml")
    intents = _intent_rows(arch)
    if len(intents) < 2:
        return _assess_plan_findings(task, cap)
    plan_path = task / "verify" / "plan.yaml"
    cases = safeyaml.as_list(_load(plan_path).get("cases"))
    pending = _uncovered(intents, [c for c in cases if isinstance(c, dict)])
    if len(pending) < 2:
        return _serial("plan", "fewer than two case_intents still need a case")
    shards = []
    for intent in pending:
        sid = _slug(intent.get("id"))
        if not sid:
            return _serial("plan", f"case_intent id is not a shard slug: {intent.get('id')}")
        shards.append({
            "id": sid,
            "agent": AGENTS["plan"],
            "writes": [shard_path("plan", sid)],
            "scope": (
                f"case_intent {sid} dimension {intent.get('dimension') or '-'}; "
                "write only this shard; do not write plan.yaml; do not set accepted"
            ),
            "units": [sid],
            "intent": {
                "id": sid,
                "slice_id": str(intent.get("slice_id") or ""),
                "baseline_item_id": str(intent.get("baseline_item_id") or ""),
                "dimension": str(intent.get("dimension") or ""),
            },
        })
    return _finish(
        "plan", shards, cap, "",
        {"verify/plan.yaml": _fingerprint(plan_path)},
        "fewer than two case drafts",
    )


def _contention(case: dict) -> tuple[str, str]:
    """Cases that share a build or a session stay in one shard.

    Maven on one module writes the same target/. Splitting it needs
    runner.parallel: true, which is the author saying these selectors do
    not share that output. frontend-http on one env shares a login.
    """
    runner = case.get("runner") if isinstance(case.get("runner"), dict) else {}
    kind = str(runner.get("kind") or "")
    if kind.startswith("maven-") and runner.get("parallel") is not True:
        return ("maven", str(runner.get("module") or "."))
    if kind == "frontend-http":
        return ("http", str(runner.get("env") or ""))
    if kind == "go-test":
        # One go test process covers any selector list in a package, and the
        # build cache is shared and concurrency-safe. Same-package cases run
        # as one shard (one invocation, results split per test name); only
        # different packages are worth splitting.
        return ("go", str(runner.get("module") or "."))
    if not kind:
        return ("unknown", "")
    return ("case", str(case.get("id") or ""))


def _case_rows(plan: dict) -> list[dict]:
    rows = []
    for case in safeyaml.as_list(plan.get("cases")):
        if not isinstance(case, dict):
            continue
        if not _accepted(case):
            continue
        if str(case.get("status") or "") == "PASS":
            continue
        rows.append(case)
    return rows


def assess_cases(task: Path, activity: str, cap: int) -> dict:
    plan_path = task / "verify" / "plan.yaml"
    plan = _load(plan_path)
    if not plan:
        return _serial(activity, "no plan.yaml")
    mode = str(plan.get("mode") or "")
    if activity == "selftest" and mode != "selftest":
        return _serial(activity, f"plan mode is {mode or 'unset'}, not selftest")
    cases = _case_rows(plan)
    if len(cases) < 2:
        return _serial(activity, "fewer than two accepted cases still to run")
    ids = [str(case.get("id") or "") for case in cases]
    if any(not _slug(cid) for cid in ids) or len(set(ids)) != len(ids):
        return _serial(activity, "case id missing, duplicated, or not a shard slug")
    groups: dict[tuple[str, str], list[dict]] = {}
    order: list[tuple[str, str]] = []
    for case in cases:
        key = _contention(case)
        if key not in groups:
            order.append(key)
            groups[key] = []
        groups[key].append(case)
    hints: list[str] = []
    maven_held = [key for key in order if key[0] == "maven" and len(groups[key]) > 1]
    if maven_held:
        names = ", ".join(f"{key[1]} ({len(groups[key])} cases)" for key in maven_held)
        hints.append(
            "shared maven module " + names
            + "; set runner.parallel: true on each of those cases to split them"
        )
    go_held = [key for key in order if key[0] == "go" and len(groups[key]) > 1]
    if go_held:
        names = ", ".join(f"{key[1]} ({len(groups[key])} cases)" for key in go_held)
        hints.append(
            "shared go package " + names
            + "; one go test -json -count=1 <pkg> -run 'A|B|...' covers them, split per-test results back into each case"
        )
    hint = "; ".join(hints)
    shards = []
    for key in order:
        members = groups[key]
        if len(members) == 1:
            sid = _slug(members[0].get("id"))
        else:
            sid = _slug(f"{key[0]}-{key[1]}".replace("/", "-"))
        if not sid:
            return _serial(activity, f"cannot name a shard for {key}")
        units = [str(case["id"]) for case in members]
        writes = [shard_path(activity, sid)]
        writes.extend(evidence_dir(unit) for unit in units)
        scope = "cases " + ",".join(units) + "; write only these paths; do not write plan.yaml; do not run mvn clean"
        shard = {
            "id": sid,
            "agent": AGENTS[activity],
            "writes": writes,
            "scope": scope,
            "units": units,
        }
        runner = members[0].get("runner") if isinstance(members[0].get("runner"), dict) else {}
        if runner.get("parallel") is True and str(runner.get("kind") or "").startswith("maven-"):
            shard["module"] = str(runner.get("module") or "")
        elif str(runner.get("kind") or "") == "go-test":
            # Same-package go cases stay one shard: the shard runs one
            # `go test -json -count=1 <pkg> -run 'A|B|...'` and splits per-test
            # results back into each case. That single process is the win over
            # per-case invocations, so never split a go package.
            selectors = [str(c.get("runner", {}).get("selector") or "") for c in members]
            selectors = [s for s in selectors if s]
            shard["module"] = str(runner.get("module") or ".")
            shard["go_test"] = True
            if selectors:
                shard["go_run"] = "-run '^" + "$|^".join(selectors) + "$'"
            shard["scope"] += "; run one go test per package with -json and split per-test results, not one process per case"
        shards.append(shard)
    result = _finish(
        activity, shards, cap, hint,
        {"verify/plan.yaml": _fingerprint(plan_path)},
        "one contention group",
    )
    if result["decision"] == "FANOUT":
        prep: list[str] = []
        for shard in result["shards"]:
            module = str(shard.get("module") or "")
            if shard.get("go_test") is True:
                # Warm the shared build cache once before the wave, so shards
                # do not each pay first-compile or fight over the cache lock.
                # An empty selector matches nothing: compile-only, no test run.
                if module not in ("", "."):
                    line = f"{module} go test -count=1 -run xx_none_xx {module}/..."
                else:
                    line = ". go build ./..."
                if line not in prep:
                    prep.append(line)
        for shard in result["shards"]:
            module = str(shard.get("module") or "")
            line = f"{module} mvn -pl {module} -am -Pex test-compile"
            if module and shard.get("go_test") is not True and line not in prep:
                prep.append(line)
        result["prep"] = prep
    return result


def assess_rootcause(task: Path, cap: int, feature: str = "", repo: Path | None = None) -> dict:
    path = task / "hypotheses.yaml"
    data = _load(path)
    items = [row for row in safeyaml.as_list(data.get("items")) if isinstance(row, dict)]
    open_items = [row for row in items if str(row.get("status") or "open") == "open"]
    proven = [row for row in items if str(row.get("status")) == "proven"]
    # Terminal checks first (agents.md 轮循环协议): the loop ends here, not
    # in the conductor's judgement. assess itself must be able to say
    # "closed" — otherwise every round looks like another wave.
    errors, _warns = hypothesis._findings(data)
    if proven and not open_items and not errors:
        others = [row for row in items
                  if str(row.get("status")) not in ("proven", "disproven", "parked")]
        if not others:
            return _serial(
                "rootcause", "root cause closed; record the step",
                "proven 过十条机检、其余候选全收口;补 impact/remedy/sufficiency 缺项后 record",
            )
    if proven and not open_items and errors:
        return _serial(
            "rootcause", "proven still fails ledger checks",
            "缺 impact/remedy/sufficiency/guard 用例等三问项;单上下文补齐后 record,不再开波",
        )
    # Round cap: a wave loop that will not converge must become a person's
    # problem, not a silent PASS.
    manifest = _load(manifest_path(task, "rootcause"))
    rounds = [row for row in safeyaml.as_list(manifest.get("rounds")) if isinstance(row, dict)]
    next_round = len(rounds) + 1
    if next_round > MAX_ROOTCAUSE_ROUNDS:
        return _serial(
            "rootcause", "round cap; take the ledger to the person",
            f"已到 {MAX_ROOTCAUSE_ROUNDS} 轮仍未收口;带台账问人,不许静默 record PASS",
        )
    if len(open_items) >= 2:
        shards = []
        for item in open_items:
            sid = _slug(item.get("id"))
            if not sid:
                return _serial("rootcause", f"hypothesis id is not a shard slug: {item.get('id')}")
            # The claim and case ride in the scope: a fresh-context shard cannot
            # see the ledger, and "hypothesis H3" alone asks it to guess what to
            # prove. A claim with no case yet (a --ledger nomination) names the
            # file so the shard's first job is to write the falsifier.
            claim = str(item.get("claim") or "").strip()
            case = str(item.get("case") or "").strip()
            scope = (
                f"hypothesis {sid}: {claim or '(claim 未写,先读 hypotheses.yaml)'}。"
                f"可证伪用例: {case or '(未写——你的第一步就是把能红能绿的用例补出来,再论证)'}。"
                "写完只写本分片文件,不改 hypotheses.yaml,不改产品代码;另一片的结论不是证据"
            )
            shards.append({
                "id": sid,
                "agent": AGENTS["rootcause"],
                "writes": [shard_path("rootcause", sid)],
                "scope": scope,
                "units": [sid],
            })
        if len({shard["id"] for shard in shards}) != len(shards):
            return _serial("rootcause", "duplicate hypothesis id")
        result = _finish(
            "rootcause", shards, cap,
            "每个分片独立取证、独立红绿;先完成的一片不取消其余,disproven 的排除依据写给 merge",
            {"hypotheses.yaml": _fingerprint(path)},
            "fewer than two open hypotheses",
        )
        return _with_round(_with_prep(result, task), next_round, task)
    # <2 open hypotheses. The axes are the split (same switch as report's
    # module/lens): one open item means the wave hunts corroborating facts
    # for it across every evidence dimension plus sibling nominations; zero
    # open means the wave is a wide net of facts and nominations only.
    # Cheap exit first: one open item that already rests on two independent
    # evidence kinds and has a case does not need six shards — the single
    # agent finishes the red/green tail.
    if len(open_items) == 1:
        item = open_items[0]
        kinds = hypothesis.kinds_of(
            [str(e) for e in safeyaml.as_list(item.get("evidence"))])
        if len(kinds) >= 2 and str(item.get("case") or "").strip():
            return _serial(
                "rootcause", "evidence already corroborated; one agent closes the tail",
                "唯一 open 假设已有两类互证证据且有可证伪用例;单上下文收尾,不开维度波",
            )
        result = _dimension_shards(task, open_item=item)
    else:
        result = _dimension_shards(task, open_item=None)
    result = _with_round(_with_prep(result, task), next_round, task)
    if result["decision"] == "FANOUT":
        # Like the lens wave (five axes always open), the evidence axes are
        # the split and the cap rises to fit them.
        result["cap"] = min(MAX_CAP, max(cap, len(EVIDENCE_AXES)))
        launched, queued = _cap_wave(result["shards"], result["cap"])
        result["shards"], result["queued"] = launched, queued
    return result


# The six evidence dimensions of a root-cause wave (the machine form of
# idev-ops.md's tool matrix): one shard per dimension, each independently
# gathering facts. Mirrors LENS_AXES — a shard sees only its own dimension,
# and a sibling's conclusion is not evidence.
EVIDENCE_AXES = {
    "log": (
        "日志",
        "digger AILogDetailQuery/AILocalLogGrep/AIErrorLogStat——按时间窗查错误日志、"
        "突增、关键词;把原始日志路径(可被别人打开)记进 facts",
    ),
    "trace": (
        "调用链",
        "sgm get_server_trace + digger trace 族——TraceId 穿透调用链到底,找最深报错 Span;"
        "注意调用链只证明走到哪里,不证明为什么",
    ),
    "hotspot": (
        "热点",
        "sgm get_server_trace_hot_code / query_profiler_log——CPU/锁/wall 热点与慢 Span;"
        "对照现象时间窗",
    ),
    "middleware": (
        "中间件",
        "joywatch 四工具——中间件(MQ/缓存/DB 连接)状态与配置;配置变更也是线索",
    ),
    "change": (
        "变更",
        "suspect-changes.py --ledger 模式的取证——时间窗内发布/回滚/配置变更记录;"
        "只取证与提名,立案归 merge",
    ),
    "code": (
        "代码",
        "codegraph context/trace + Read——读源码逻辑;code 维度的 fact 必须带 file:line,"
        "只有端点没有行号的记 UNPROVEN",
    ),
}
EVIDENCE_TAIL = (
    "; 只做本维度;facts/supports/contradicts 里只写能被别人打开的证据路径,"
    "nominations 只提名不立案(立案归导体的 merge);零事实合法且要明说;"
    "另一片的结论不是证据"
)


def _dimension_shards(task: Path, open_item: dict | None) -> dict:
    """One shard per evidence dimension — corroborate or wide-net.

    `open_item` set: the directed mode. Every shard hunts facts that support
    or contradict that one hypothesis (feeding proven-needs-two-sources) and
    nominates sibling candidates (feeding 穷举候选). `open_item` None: the
    wide-net mode, facts and nominations only — the ledger has nothing open,
    so the wave's whole job is to fill it with evidence-backed nominations.
    Shards never write the ledger; merge files them in (suspect-changes
    --ledger semantics). proven cannot come out of a dimension wave — the
    red/green switch still lives in the verify module.
    """
    shards = []
    for axis, (zh, rule) in EVIDENCE_AXES.items():
        if open_item is not None:
            hid = str(open_item.get("id") or "")
            claim = str(open_item.get("claim") or "").strip()
            case = str(open_item.get("case") or "").strip()
            head = (
                f"维度「{zh}」定向取证 hypothesis {hid}: {claim or '(claim 未写)'}。"
                f"可证伪用例: {case or '(未写)'}。"
                "目标: 本维度里支持或反驳它的可打开证据,以及相邻候选的提名"
            )
        else:
            head = (
                f"维度「{zh}」广撒网取证: 台账里没有 open 假设。"
                "目标: 本维度里与现象时间窗相关的可打开证据,以及候选原因的提名"
            )
        shards.append({
            "id": f"dim-{axis}",
            "agent": AGENTS["rootcause"],
            "writes": [shard_path("rootcause", f"dim-{axis}")],
            "scope": (
                f"{head}; 尺与工具: {rule}; "
                f"write {shard_path('rootcause', f'dim-{axis}')}: "
                "schema: shard: dim-<axis>; facts: [路径或 file:line]; "
                "supports: [路径](定向模式,支持该假设的证据); "
                "contradicts: [路径](定向模式,反驳该假设的证据); "
                "nominations: [{claim: 一句话猜想, evidence: 证据路径}]"
                f"{EVIDENCE_TAIL}"
            ),
            "units": [f"dim-{axis}"],
            "dimension": "evidence",
        })
    manifest_guard = {"hypotheses.yaml": _fingerprint(task / "hypotheses.yaml")}
    return _finish(
        "rootcause", shards, len(EVIDENCE_AXES),
        "维度波: 每片只取证与提名,立案与并证据归导体的 merge;"
        "先完成的一片不取消其余",
        manifest_guard,
        "no evidence axes",
    )


def _with_round(result: dict, round_no: int, task: Path) -> dict:
    """Stamp the round on a rootcause decision, for render and the manifest.

    The history rides along too: write_manifest rewrites the whole file from
    the result, so the closed rounds must be carried in the result or every
    assess would wipe what _append_round recorded (round numbers would reset
    and the cap would never fire).
    """
    result["round"] = round_no
    manifest = _load(manifest_path(task, "rootcause"))
    history = [row for row in safeyaml.as_list(manifest.get("rounds")) if isinstance(row, dict)]
    if history:
        result["rounds"] = history
    return result


def _with_prep(result: dict, task: Path) -> dict:
    """obs-probe PREP when the ticket's ops.yaml carries appName/window.

    Two probes decide the observation channel's fate before the wave burns
    six shards against a dead one (agent-smoke 降轮三件套).
    """
    if result.get("decision") != "FANOUT":
        return result
    ops = _load(task / "ops.yaml") if (task / "ops.yaml").is_file() else _load(task / "work" / "ops.yaml")
    app = str(ops.get("app") or ops.get("appName") or "").strip()
    if not app:
        return result
    win = ops.get("window") if isinstance(ops.get("window"), dict) else {}
    window = f"{win.get('from') or ''}..{win.get('to') or ''}"
    root = kind_agents.kernel_root()
    result.setdefault("prep", [])
    line = f"python3 {root}/scripts/obs-probe.py --app {app}"
    if win.get("from") or win.get("to"):
        line += f" --window {window}"
    if line not in result["prep"]:
        result["prep"].append(line)
    return result


def _source_path(path: str) -> bool:
    parts = Path(path).parts
    if not parts or any(part.startswith(".") or part in SKIP_DIR for part in parts):
        return False
    if path.startswith("docs/task/") or path == "docs/task":
        return False
    return Path(path).suffix.lower() in SOURCE_EXT


# The five review axes (coding-tables §3.8), one independent deep-read each.
# When a change touches one module only, module splitting cannot help — the
# axes are the other natural boundary: five reviewers, one axis each, every
# changed file in every scope. No axis×module cross product: the module shard
# (all axes) and the axis shard (all modules) read the same file on the same
# axis and would produce duplicate findings, and _merge_report renumbers but
# never dedupes. The two dimensions are complementary, and the switch between
# them (module count) is deterministic.
LENS_AXES = {
    "correctness": (
        "正确性",
        "coding.md 文首底线 1/3(每段有依据 / 关键路径失败条件)与 §2 逐条; "
        "T8(吞异常)/T11/C7; T14/C20。"
        "本片还承担机械扫描记账: 共享 PREP 扫描日志里每条 blocking / problems / lang 的 "
        "file:line 都要写成 FINDING(其余轴片不写扫描行); lean-review 的 code 镜头清单也附本片。"
    ),
    "readability": (
        "可读性",
        "coding.md 底线 4「码如文字」与规范总则; C1/C5/C12; coding-tables §2.4 行数阈值。",
    ),
    "architecture": (
        "架构",
        "coding.md 底线 1/2/5; canon.md T#/A#; coding-tables §1/§3(两顶帽子)。"
        "codegraph one-hop 影响面提示(波及而未改的调用方)归本片。",
    ),
    "security": (
        "安全",
        "coding-tables §3.8 第 5 条触发面(身份/输入/出站/密钥); security-and-hardening。"
        "方法: source-to-sink 数据流追踪(2026-12-18 吸纳自 fine-code-review-security-auditor)"
        "——每个外部输入视为潜在载荷,追到敏感操作为止;只认代码事实,不认「调用方会保证安全」。"
        "四类最小覆盖: 注入(输入入口→转义/参数化→DB/exec/file open)、"
        "鉴权(接口注册→中间件链→受保护资源)、凭证(配置/常量/测试代码)、"
        "泄露(错误路径→日志/响应/调试输出)。"
        "安全 FINDING 必须带 Source(入口 file:line)→ Sink(敏感操作 file:line)→ 传播路径三行,"
        "只有端点没有链路的记 UNPROVEN;没有完成覆盖不写「安全过」。"
    ),
    "performance": (
        "性能",
        "coding.md 底线 5; T9(无基线不优化)/T10; 栈指南的性能条目。",
    ),
}
# Every lens shard carries the same contract tail.
LENS_TAIL = (
    "; 每条 FINDING 带一行「轴: <名>」; 只做本轴,另一片的结论不是证据; "
    "零 finding 合法且要明说"
)


def _lens_shards(files: list[str]) -> list[dict]:
    """One shard per review axis, over every changed source."""
    shown = ", ".join(files[:40])
    if len(files) > 40:
        shown += f" (+{len(files) - 40} more)"
    shards = []
    for axis, (zh, rule) in LENS_AXES.items():
        shards.append({
            "id": f"lens-{axis}",
            "agent": AGENTS["report"],
            "writes": [f"review/shards/lens-{axis}.md"],
            "scope": (
                f"五轴之「{zh}」深读全部改动源: {shown}; "
                f"write review/shards/lens-{axis}.md; "
                f"尺: {rule}; "
                "each formal finding is a ### FINDING block with 位置 / 根据 / 失败场景 / 修复建议; "
                "files not opened go under ### UNPROVEN; do not write review.md; do not number I*"
                f"{LENS_TAIL}"
            ),
            "units": files,
            "dimension": "lens",
        })
    return shards


def _changed_sources(repo: Path) -> list[str]:
    if not (repo / ".git").exists():
        return []
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain", "-uall"],
            check=False, capture_output=True, text=True,
        )
    except OSError:
        return []
    if proc.returncode != 0:
        return []
    found = []
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        path = line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ", 1)[1].strip()
        if _source_path(path):
            found.append(path)
    return found


def _drafts(task: Path, shards: list[dict]) -> tuple[list[dict], list[dict]]:
    """Shards whose primary file is already on disk, then the ones an agent still has to write."""
    drafted: list[dict] = []
    pending: list[dict] = []
    for shard in shards:
        rel = str((shard.get("writes") or [""])[0])
        if rel and (task / rel).is_file():
            drafted.append(shard)
        else:
            pending.append(shard)
    return drafted, pending


def assess_report(task: Path, repo: Path, cap: int) -> dict:
    """Deep-read changed source — by top-level module, or by review axis.

    Two mutually exclusive waves: >= 2 modules keep the module split (each
    shard walks all five axes over its module); a single module switches to
    the lens split (five shards, one axis each, over every changed file) —
    that is the case that used to be one reviewer doing five axes in one
    pass, and it is the common big-change shape.
    """
    groups: dict[str, list[str]] = {}
    order: list[str] = []
    for path in _changed_sources(repo):
        module = path.split("/", 1)[0] if "/" in path else "root"
        if not _slug(module):
            continue
        if module not in groups:
            order.append(module)
            groups[module] = []
        groups[module].append(path)
    if not order:
        return _serial("report", "no changed sources to review")
    if len(order) == 1:
        # Single module (or all root): the axes are the split. The five
        # axes always open (§3.8 必开), so a lens wave's effective cap is
        # raised to fit them — `--cap` below 2 still collapses via _finish.
        shards = _lens_shards(groups[order[0]])
        drafted, pending = _drafts(task, shards)
        if drafted and _signed_findings(task):
            return _serial("report", "review.md is already signed; record the step, do not delegate")
        result = _launch(
            "report", pending, drafted, min(MAX_CAP, max(cap, len(LENS_AXES))),
            {"review.md": _fingerprint(task / "review.md")},
            "fewer than two lens drafts",
        )
        if result["decision"] == "FANOUT" and result.get("resume") != "merge":
            root = kind_agents.kernel_root()
            result["prep"] = [f"bash {root}/scripts/coding-scan.sh {repo}"]
        return result
    shards = []
    for module in order:
        files = groups[module]
        shown = ", ".join(files[:40])
        if len(files) > 40:
            shown += f" (+{len(files) - 40} more)"
        shards.append({
            "id": module,
            "agent": AGENTS["report"],
            "writes": [f"review/shards/{module}.md"],
            "scope": (
                f"module {module}; deep-read only these changed sources: {shown}; "
                f"write review/shards/{module}.md; "
                "each formal finding is a ### FINDING block with 位置 / 根据 / 失败场景 / 修复建议; "
                "files not opened go under ### UNPROVEN; do not write review.md; do not number I*; "
                "本片按五轴逐轴过该模块"
            ),
            "units": files,
            "dimension": "module",
        })
    drafted, pending = _drafts(task, shards)
    if drafted and _signed_findings(task):
        return _serial("report", "review.md is already signed; record the step, do not delegate")
    result = _launch(
        "report", pending, drafted, cap,
        {"review.md": _fingerprint(task / "review.md")},
        "fewer than two module drafts",
    )
    if result["decision"] == "FANOUT" and result.get("resume") != "merge":
        root = kind_agents.kernel_root()
        result["prep"] = [f"bash {root}/scripts/coding-scan.sh {repo}"]
    return result


def lease_globs(ticket: str, writes: list[str]) -> list[str]:
    """Repo-relative patterns for one shard. A directory write keeps a trailing slash."""
    out = []
    base = ticket.strip().strip("/")
    for raw in writes:
        rel = str(raw).strip().lstrip("./")
        if not rel or rel.startswith("/") or ".." in Path(rel).parts:
            raise ValueError(rel)
        if rel.endswith("/"):
            out.append(f"{base}/{rel.rstrip('/')}/**")
        else:
            out.append(f"{base}/{rel}")
    return out


def _covers_feature(path: str) -> bool:
    name = path.strip().strip("/")
    return name in ("", "*", "**") or "**" in Path(name).parts or name.endswith("/**")


def _include_paths(task: Path) -> list[str]:
    arch = _load(task / "arch.yaml")
    out = []
    for row in safeyaml.as_list(arch.get("impact_candidates")):
        if isinstance(row, dict) and row.get("include") is True:
            rel = str(row.get("path") or "").strip()
            if rel:
                out.append(rel)
    return out


def assess_sources(task: Path, activity: str, cap: int) -> dict:
    paths = _include_paths(task)
    if any(_covers_feature(rel) for rel in paths):
        return _serial(activity, "an include path covers the feature")
    groups: dict[str, list[str]] = {}
    order: list[str] = []
    for rel in paths:
        module = Path(rel).parts[0] if Path(rel).parts else rel
        if module not in groups:
            order.append(module)
            groups[module] = []
        groups[module].append(rel)
    shards = []
    for module in order:
        files = groups[module]
        shards.append({
            "id": module,
            "agent": "idev-coder",
            "writes": files,
            "scope": "edit only " + ", ".join(files),
            "units": files,
        })
    return _finish(
        activity, shards, cap, "",
        {"arch.yaml": _fingerprint(task / "arch.yaml")},
        "fewer than two include modules",
    )


# A fix round's units are the findings, and their anchors name the files.
# review-findings.py enforces the anchor (finding-needs-anchor), so a fixable
# I* always carries one; that is what makes a by-file split possible at all.
FIX_FINDING = re.compile(r"(?m)^### (I\d+) (?:已签收|待签收)\b")
FIX_ANCHOR = re.compile(r"[\w./-]+\.\w+:[\w.$<>-]+")
# 2026-12-16: one review.fix took 25200s on 8 findings in a single module —
# the module split cannot help there, and a 7h agent only gets slower as its
# context grows. Five or more fixable findings on two or more files split by
# file; below that one agent finishes before the overhead pays.
FIX_SPLIT_MIN = 5


def _fixable_findings(task: Path) -> list[tuple[str, str]] | None:
    """(I*, file) pairs this fix round could touch, or None when one carries
    no file anchor — without an anchor the file cannot be attributed, so the
    wave cannot be split safely."""
    path = _review_path(task)
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    out: list[tuple[str, str]] = []
    for match in FIX_FINDING.finditer(text):
        fid = match.group(1)
        nxt = text.find("\n### ", match.end())
        body = text[match.end(): nxt if nxt != -1 else len(text)]
        hit = FIX_ANCHOR.search(body)
        if hit is None:
            return None
        out.append((fid, hit.group(0).rsplit(":", 1)[0]))
    return out


def assess_fix(task: Path, cap: int) -> dict:
    """review.fix: the module split first; a single module with many fixable
    findings splits by the files their anchors name.

    A shard's WRITES are the finding files, so the write-set rule the fix
    round already lives by (disjoint writes, one lease per shard) is the same
    one the module split uses. Findings anchored outside the include paths,
    or without an anchor, keep the round serial — the split must never widen
    what a fix round is allowed to touch.
    """
    module_split = assess_sources(task, "fix", cap)
    if module_split["decision"] == "FANOUT":
        return module_split
    findings = _fixable_findings(task)
    if findings is None:
        return _serial("fix", "a finding has no file anchor; one agent keeps the round")
    if len(findings) < FIX_SPLIT_MIN:
        return module_split
    include = _include_paths(task)
    groups: dict[str, list[str]] = {}
    order: list[str] = []
    for fid, ffile in findings:
        inside = ffile in include or any(
            ffile.startswith(rel.rstrip("/") + "/") for rel in include
        )
        if not inside:
            return _serial("fix", "finding %s anchors outside the include paths" % fid)
        if ffile not in groups:
            order.append(ffile)
            groups[ffile] = []
        groups[ffile].append(fid)
    if len(order) < 2:
        return module_split
    shards = []
    for n, ffile in enumerate(order, 1):
        fids = groups[ffile]
        shards.append({
            "id": "fix%d-%s" % (n, Path(ffile).stem),
            "agent": AGENTS["fix"],
            "writes": [ffile],
            "scope": (
                "fix only findings %s, anchored in %s; one RED_FIRST per finding; "
                "edit only this file; do not renumber or restate other findings; "
                "review.md is not yours to write"
                % (",".join(fids), ffile)
            ),
            "units": fids,
        })
    return _finish(
        "fix", shards, cap, "",
        {"arch.yaml": _fingerprint(task / "arch.yaml"),
         "review.md": _fingerprint(_review_path(task))},
        "findings share one file",
    )


def assess(feature: str, activity: str, repo: Path | None = None, cap: int = DEFAULT_CAP) -> dict:
    if activity not in ACTIVITIES:
        raise ValueError(activity)
    cap = min(max(int(cap), 1), MAX_CAP)
    task = task_of(feature, repo)
    place = base_of(feature, activity, repo)
    if activity in doc_home.PROCESS_ACTIVITIES:
        if not task.is_dir() and not place.is_dir():
            return _serial(activity, "no ticket")
    elif not task.is_dir():
        return _serial(activity, "no ticket")
    if activity == "plan":
        return assess_plan(task, cap)
    if activity == "report":
        return assess_report(place, (repo or Path.cwd()).resolve(), cap)
    if activity == "rootcause":
        return assess_rootcause(place, cap, feature=feature, repo=repo)
    if activity in ("code", "fix"):
        # fix first tries the by-file finding split (2026-12-16): a single
        # module with 8 fixable findings used to be one 7h agent.
        if activity == "fix":
            return assess_fix(task, cap)
        return assess_sources(task, activity, cap)
    return assess_cases(task, activity, cap)


def render(result: dict, feature: str) -> str:
    activity = result["activity"]
    if result.get("resume") == "merge":
        return "\n".join([
            f"MERGE {activity} shard drafts are in; do not delegate",
            "MERGE python3 scripts/fanout.py merge --feature "
            f"{feature} --activity {activity}",
            _dock("MERGE-DUE", "%s shard drafts are in" % activity),
        ])
    lines = []
    pending = {str(item) for item in (result.get("pending_ids") or [])}
    if result.get("round"):
        lines.append(f"ROUND {result['round']} {activity}")
    if result["decision"] == "SERIAL":
        lines.append(f"SERIAL {activity} {result['reason']}")
        lines.append(_dock("DELEGATE", "%s stays one agent: %s" % (activity, result["reason"])))
    else:
        shown = [shard for shard in result["shards"] if not pending or str(shard["id"]) in pending]
        lines.append(f"FANOUT {activity} {len(shown)} cap={result['cap']}")
        lines.append(_dock("PARALLEL-WAVE", "%s splits into %d shards" % (activity, len(shown))))
        for prep in result.get("prep") or []:
            lines.append(f"PREP {prep}")
        for shard in shown:
            writes = ",".join(shard["writes"])
            lines.append(f"SHARD {shard['id']} AGENT {shard['agent']} WRITES {writes}")
            lines.append(f"SCOPE {shard['scope']}")
        for shard in result.get("queued") or []:
            lines.append(f"QUEUED {shard['id']}")
        if result.get("queued"):
            lines.append(_dock("CAP-REACHED", "%d shards queue behind cap=%d" % (len(result["queued"]), result["cap"])))
        lines.append(
            "MERGE python3 scripts/fanout.py merge --feature "
            f"{feature} --activity {activity}"
        )
        lines.append(
            "LEASE workflow.py delegate <step> --shard <id> for each SHARD; "
            "that lease covers only the shard WRITES"
        )
    if result.get("hint"):
        lines.append(f"HINT {result['hint']}")
    return "\n".join(lines)


def _dock(reason: str, detail: str) -> str:
    """One observability line, same wording as drive/workflow's dock.

    fanout's assess is one of the four inner loops (agents.md「统一停靠表」,
    proposal 20261117 B2): its verdict is where the conductor stops. A
    DOCK line on the verdict keeps the four loops speaking one vocabulary
    without fanout gaining a state of its own.
    """
    return "DOCK reason=%s loop=fanout %s" % (reason, detail)


def write_manifest(feature: str, result: dict, repo: Path | None) -> Path | None:
    task = base_of(feature, str(result.get("activity") or ""), repo)
    if not task.is_dir() and str(result.get("activity") or "") not in doc_home.PROCESS_ACTIVITIES:
        return None
    path = manifest_path(task, result["activity"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(safeyaml.dump(result), encoding="utf-8")
    return path


def _guard_ok(task: Path, result: dict) -> str:
    for rel, digest in (result.get("guards") or {}).items():
        current = _fingerprint(task / rel)
        if current != digest:
            return rel
    return ""


def _rel_file(path: str) -> bool:
    if not path or path.startswith("/") or ".." in Path(path).parts:
        return False
    return True


def _take_finding(shard: dict, body: dict, cases: list[dict], known: set[str], included: list[str]) -> str:
    finding = str(shard.get("finding") or "")
    drafted = [row for row in safeyaml.as_list(body.get("cases")) if isinstance(row, dict)]
    if not drafted:
        return f"shard {finding} drafted no case"
    for raw in safeyaml.as_list(body.get("paths")):
        rel = str(raw or "").strip()
        if not _rel_file(rel):
            return f"shard {finding} path {raw!r} is not a repo-relative file"
        if rel not in included:
            included.append(rel)
    for drafted_case in drafted:
        case = dict(drafted_case)
        if str(case.get("finding") or "") != finding:
            return f"shard {finding} case must set finding: {finding}"
        cid = str(case.get("id") or "")
        if not _slug(cid):
            return f"shard {finding} case id {cid!r} is not a slug"
        if cid in known:
            return f"shard {finding} case {cid} is already in plan.yaml"
        case["accepted"] = False
        case["status"] = "UNPROVEN"
        case.setdefault("evidence", "not run")
        cases.append(case)
        known.add(cid)
    return ""


def _write_includes(task: Path, paths: list[str]) -> None:
    if not paths:
        return
    arch_path = task / "arch.yaml"
    arch = _load(arch_path)
    rows = [row for row in safeyaml.as_list(arch.get("impact_candidates")) if isinstance(row, dict)]
    have = {str(row.get("path") or "") for row in rows}
    for rel in paths:
        if rel in have:
            continue
        rows.append({"path": rel, "hop": 0, "include": True})
        have.add(rel)
    if not arch:
        arch = {"schema_version": 1, "feature": task.name}
    arch["impact_candidates"] = rows
    arch_path.write_text(safeyaml.dump(arch), encoding="utf-8")


def _merge_plan(task: Path, result: dict) -> int:
    plan_path = task / "verify" / "plan.yaml"
    plan = _load(plan_path)
    cases = [row for row in safeyaml.as_list(plan.get("cases")) if isinstance(row, dict)]
    known = {str(row.get("id")) for row in cases}
    triples = [_triple(row) for row in cases]
    included: list[str] = []
    for shard in result["shards"]:
        body = _load(task / shard["writes"][0])
        if shard.get("finding"):
            err = _take_finding(shard, body, cases, known, included)
            if err:
                print(f"BLOCKED {err}", file=sys.stderr)
                return 2
            continue
        intent = shard.get("intent") or {}
        drafted = [row for row in safeyaml.as_list(body.get("cases")) if isinstance(row, dict)]
        if len(drafted) != 1:
            print(f"BLOCKED shard {shard['id']} must draft one case", file=sys.stderr)
            return 2
        case = dict(drafted[0])
        if str(case.get("id") or "") != intent.get("id"):
            print(f"BLOCKED shard {shard['id']} case id must be {intent.get('id')}", file=sys.stderr)
            return 2
        if _triple(case) != _triple(intent):
            print(f"BLOCKED shard {shard['id']} drifted from its case_intent", file=sys.stderr)
            return 2
        if case["id"] in known or _triple(case) in triples:
            print(f"BLOCKED shard {shard['id']} is already in plan.yaml", file=sys.stderr)
            return 2
        case["accepted"] = False
        case["status"] = "UNPROVEN"
        case.setdefault("evidence", "not run")
        cases.append(case)
        known.add(case["id"])
        triples.append(_triple(case))
    if not plan:
        plan = {"schema_version": 1, "feature": task.name, "accepted": False}
    plan["cases"] = cases
    plan.setdefault("accepted", False)
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(safeyaml.dump(plan), encoding="utf-8")
    _write_includes(task, included)
    print(f"OK   merged {len(result['shards'])} plan shards -> {plan_path}")
    return 0


def _marked_blocks(text: str) -> tuple[list[str], list[str], bool]:
    """FINDING and UNPROVEN bodies. The third value is whether either marker appeared."""
    findings: list[str] = []
    unproven: list[str] = []
    mode = ""
    buf: list[str] = []
    seen = False

    def flush() -> None:
        body = "\n".join(buf).strip()
        if mode == "finding" and body:
            findings.append(body)
        elif mode == "unproven" and body:
            unproven.append(body)

    for line in text.splitlines():
        stripped = line.strip()
        if stripped == "### FINDING":
            flush()
            buf = []
            mode = "finding"
            seen = True
            continue
        if stripped == "### UNPROVEN":
            flush()
            buf = []
            mode = "unproven"
            seen = True
            continue
        if line.startswith("### "):
            flush()
            buf = []
            mode = ""
            continue
        if mode:
            buf.append(line)
    flush()
    return findings, unproven, seen


def _merge_report(task: Path, result: dict) -> int:
    findings: list[str] = []
    unproven: list[str] = []
    for shard in result["shards"]:
        text = (task / shard["writes"][0]).read_text(encoding="utf-8", errors="replace")
        found, missed, seen = _marked_blocks(text)
        if not seen:
            print(f"BLOCKED shard {shard['id']} needs ### FINDING or ### UNPROVEN", file=sys.stderr)
            return 2
        findings.extend(found)
        if missed:
            unproven.append(f"### {shard['id']}\n" + "\n\n".join(missed))
    lines = [
        "# Review",
        "",
        f"feature: {task.name}",
        "by: idev-reviewer",
        "",
        "本步只记账，状态一律**待签收**。分片合并。审查者: idev-reviewer。",
        "",
        "## 正式发现",
        "",
    ]
    if not findings:
        lines.append("- 无")
    for number, body in enumerate(findings, start=1):
        lines.append(f"### I{number} 待签收")
        lines.append("")
        lines.append(body)
        lines.append("")
    lines.append("## UNPROVEN")
    lines.append("")
    lines.append("\n\n".join(unproven) if unproven else "- 无")
    lines.append("")
    path = task / "review.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    print(f"OK   merged {len(result['shards'])} report shards -> {path}")
    return 0


def _merge_run(task: Path, result: dict) -> int:
    plan_path = task / "verify" / "plan.yaml"
    plan = _load(plan_path)
    if not plan:
        print("BLOCKED no plan.yaml to merge into", file=sys.stderr)
        return 2
    by_id = {}
    for row in safeyaml.as_list(plan.get("cases")):
        if isinstance(row, dict) and row.get("id"):
            by_id[str(row["id"])] = row
    for shard in result["shards"]:
        body = _load(task / shard["writes"][0])
        updates = [row for row in safeyaml.as_list(body.get("cases")) if isinstance(row, dict)]
        got = [str(row.get("id") or "") for row in updates]
        if got != list(shard["units"]):
            print(f"BLOCKED shard {shard['id']} cases {got} != {list(shard['units'])}", file=sys.stderr)
            return 2
        for row in updates:
            cid = str(row["id"])
            target = by_id.get(cid)
            if target is None:
                print(f"BLOCKED shard {shard['id']} names unknown case {cid}", file=sys.stderr)
                return 2
            status = str(row.get("status") or "")
            if status not in CASE_STATUS:
                print(f"BLOCKED shard {shard['id']} status {status}", file=sys.stderr)
                return 2
            evidence = str(row.get("evidence") or "")
            home = evidence_dir(cid)
            if status in ("PASS", "FAIL"):
                if not _rel_file(evidence) or not evidence.startswith(home):
                    print(f"BLOCKED shard {shard['id']} evidence must stay under {home}", file=sys.stderr)
                    return 2
                if not (task / evidence).is_file():
                    print(f"BLOCKED shard {shard['id']} evidence file missing: {evidence}", file=sys.stderr)
                    return 2
            elif not evidence or not _rel_file(evidence):
                print(f"BLOCKED shard {shard['id']} needs an evidence note", file=sys.stderr)
                return 2
            target["status"] = status
            target["evidence"] = evidence
    plan_path.write_text(safeyaml.dump(plan), encoding="utf-8")
    print(f"OK   merged {len(result['shards'])} run shards -> {plan_path}")
    return 0


def _shard_update(task: Path, shard: dict) -> dict | str:
    """The hypothesis fields one shard may change, or an error string."""
    body = _load(task / shard["writes"][0])
    hid = shard["id"]
    if str(body.get("shard") or "") != hid:
        return f"shard file does not name {hid}"
    status = str(body.get("status") or "")
    if status not in HYPO_STATUS:
        return f"shard {hid} status {status}"
    evidence = [str(item) for item in safeyaml.as_list(body.get("evidence")) if str(item).strip()]
    note = str(body.get("note") or "")
    if status == "proven" and not evidence:
        return f"shard {hid} proven without evidence"
    if status in ("disproven", "parked") and not note.strip():
        return f"shard {hid} {status} without a note"
    repro = str(body.get("repro") or "")
    if repro and repro not in hypothesis.REPRO:
        return f"shard {hid} repro {repro}"
    return {"id": hid, "status": status, "evidence": evidence, "note": note, "repro": repro}


def _merge_rootcause(task: Path, feature: str, result: dict) -> int:
    path = task / "hypotheses.yaml"
    updates = []
    for shard in result["shards"]:
        update = _shard_update(task, shard)
        if isinstance(update, str):
            print(f"BLOCKED {update}", file=sys.stderr)
            return 2
        updates.append(update)

    class Missing(Exception):
        def __init__(self, hid: str) -> None:
            self.hid = hid

    def apply(data: dict) -> dict:
        data.setdefault("schema_version", 1)
        data.setdefault("feature", feature)
        data.setdefault("items", [])
        for update in updates:
            item = hypothesis.find(safeyaml.as_list(data.get("items")), update["id"])
            if item is None:
                raise Missing(update["id"])
            have = [str(x) for x in safeyaml.as_list(item.get("evidence"))]
            for piece in update["evidence"]:
                if piece not in have:
                    have.append(piece)
            item["evidence"] = have
            item["status"] = update["status"]
            if update["note"]:
                item["note"] = update["note"]
            if update["repro"]:
                item["repro"] = update["repro"]
            item["at"] = hypothesis.now()
            data = hypothesis._merge_item(data, item)
        return data

    try:
        safeyaml.save_locked(path, apply)
    except Missing as exc:
        print(f"BLOCKED no such hypothesis: {exc.hid}", file=sys.stderr)
        return 2
    print(f"OK   merged {len(result['shards'])} rootcause shards -> {path}")
    _append_round(task, result)
    return 0


def _dim_update(task: Path, shard: dict) -> dict | str:
    """What one evidence-dimension shard may carry back, or an error string.

    Facts only — a dimension shard can never set status: proven is the red/
    green switch and stays in the verify module, and the ledger's single
    writer is this merge (suspect-changes --ledger semantics).
    """
    body = _load(task / shard["writes"][0])
    sid = shard["id"]
    if str(body.get("shard") or "") != sid:
        return f"shard file does not name {sid}"
    if str(body.get("status") or "").strip():
        return f"shard {sid} sets status {body.get('status')!r} — 维度片不出 status,红绿归 verify 模块"
    facts = [str(x) for x in safeyaml.as_list(body.get("facts")) if str(x).strip()]
    supports = [str(x) for x in safeyaml.as_list(body.get("supports")) if str(x).strip()]
    contradicts = [str(x) for x in safeyaml.as_list(body.get("contradicts")) if str(x).strip()]
    nominations = []
    for row in safeyaml.as_list(body.get("nominations")):
        if not isinstance(row, dict):
            return f"shard {sid} nomination is not a mapping: {row!r}"
        claim = str(row.get("claim") or "").strip()
        if not claim:
            return f"shard {sid} nomination without a claim"
        nominations.append({
            "claim": claim,
            "evidence": [str(x) for x in safeyaml.as_list(row.get("evidence")) if str(x).strip()],
        })
    return {
        "id": sid,
        "facts": facts,
        "supports": supports,
        "contradicts": contradicts,
        "nominations": nominations,
    }


def _merge_rootcause_dims(task: Path, feature: str, result: dict) -> int:
    """Fold evidence-dimension shards into the ledger.

    supports/contradicts feed the one open hypothesis (directed mode;
    supports go into evidence, contradicts land in the note so the
    conductor sees the counter-facts without them counting as evidence —
    「仲裁不是证据」的同一红线). nominations become new open items,
    exactly like suspect-changes --ledger: claim + evidence, case blank —
    the next round's first job is the falsifier.
    """
    path = task / "hypotheses.yaml"
    updates = []
    for shard in result["shards"]:
        update = _dim_update(task, shard)
        if isinstance(update, str):
            print(f"BLOCKED {update}", file=sys.stderr)
            return 2
        updates.append(update)
    has_open = any(
        str(row.get("status") or "open") == "open"
        for row in safeyaml.as_list(_load(path).get("items")) if isinstance(row, dict)
    )
    if not has_open and any(u["supports"] or u["contradicts"] for u in updates):
        print("BLOCKED directed-mode shards (supports/contradicts) but the ledger "
              "has no open hypothesis", file=sys.stderr)
        return 2

    def apply(data: dict) -> dict:
        data.setdefault("schema_version", 1)
        data.setdefault("feature", feature)
        data.setdefault("items", [])
        items = safeyaml.as_list(data.get("items"))
        # Directed mode: supports/contradicts all ride onto the one open item.
        open_ids = [str(i.get("id")) for i in items
                    if isinstance(i, dict) and str(i.get("status") or "open") == "open"]
        if open_ids:
            item = hypothesis.find(items, open_ids[0])
            have = [str(x) for x in safeyaml.as_list(item.get("evidence"))]
            counters = []
            for update in updates:
                for piece in update["supports"]:
                    if piece not in have:
                        have.append(piece)
                counters.extend(update["contradicts"])
            item["evidence"] = have
            if counters:
                prior = str(item.get("note") or "")
                joined = "; ".join(counters)
                item["note"] = f"{prior}; r{result.get('round') or '?'} 反驳事实: {joined}" if prior \
                    else f"r{result.get('round') or '?'} 反驳事实: {joined}"
            item["at"] = hypothesis.now()
            data = hypothesis._merge_item(data, item)
        # Nominations become open items — every wave, directed or wide-net.
        for update in updates:
            for nom in update["nominations"]:
                data["items"].append({
                    "id": hypothesis.next_id(safeyaml.as_list(data.get("items"))),
                    "claim": nom["claim"],
                    "case": "",
                    "evidence": nom["evidence"],
                    "repro": "pending",
                    "status": "open",
                    "blast": {"baseline": [], "guard": []},
                    "window": {"from": "", "to": "", "source": ""},
                    "impact": "",
                    "remedy": "",
                    "at": hypothesis.now(),
                    "note": f"r{result.get('round') or '?'} 维度波提名(来源分片 {update['id']})",
                })
        return data

    safeyaml.save_locked(path, apply)
    print(f"OK   merged {len(result['shards'])} dimension shards -> {path}")
    _append_round(task, result)
    return 0


def _append_round(task: Path, result: dict) -> None:
    """Record the closed round in the manifest's rounds history.

    Purely additive: older readers ignore the key. The next assess derives
    its round number from len(rounds)+1 — one source of truth, no new state.
    """
    path = manifest_path(task, "rootcause")
    if not path.is_file():
        return
    data = _load(path)
    rounds = [row for row in safeyaml.as_list(data.get("rounds")) if isinstance(row, dict)]
    rounds.append({
        "round": int(result.get("round") or len(rounds) + 1),
        "at": hypothesis.now(),
        "shards": [str(s.get("id")) for s in safeyaml.as_list(result.get("shards"))],
        "merged_at": hypothesis.now(),
    })
    data["rounds"] = rounds
    data["round"] = rounds[-1]["round"]
    path.write_text(safeyaml.dump(data), encoding="utf-8")


def merge(feature: str, activity: str, repo: Path | None = None) -> int:
    if activity not in ACTIVITIES:
        print(f"BLOCKED unknown activity {activity}", file=sys.stderr)
        return 2
    task = base_of(feature, activity, repo)
    path = manifest_path(task, activity)
    result = _load(path)
    if result.get("decision") != "FANOUT" or result.get("activity") != activity:
        print(f"BLOCKED {path} is not a FANOUT manifest for {activity}", file=sys.stderr)
        return 2
    moved = _guard_ok(task, result)
    if moved:
        print(f"BLOCKED {moved} changed after assess; a shard must not write it", file=sys.stderr)
        return 2
    if activity in ("code", "fix"):
        print(f"OK   {activity} shards keep their include paths; record the step once")
        return 0
    for shard in safeyaml.as_list(result.get("shards")):
        rel = (shard.get("writes") or [""])[0]
        if not (task / rel).is_file():
            print(f"BLOCKED missing shard file {rel}", file=sys.stderr)
            return 2
    if activity == "plan":
        return _merge_plan(task, result)
    if activity == "report":
        return _merge_report(task, result)
    if activity == "rootcause":
        if result.get("dimension") or any(
            str(s.get("dimension")) == "evidence" for s in safeyaml.as_list(result.get("shards"))
        ):
            return _merge_rootcause_dims(task, feature, result)
        return _merge_rootcause(task, feature, result)
    return _merge_run(task, result)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, help="product checkout (default: cwd)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    assess_cmd = sub.add_parser("assess", help="decide SERIAL or FANOUT")
    assess_cmd.add_argument("--feature", required=True)
    assess_cmd.add_argument("--activity", required=True, choices=ACTIVITIES)
    assess_cmd.add_argument("--cap", type=int, default=DEFAULT_CAP)

    merge_cmd = sub.add_parser("merge", help="fold shard files into the single ledger")
    merge_cmd.add_argument("--feature", required=True)
    merge_cmd.add_argument("--activity", required=True, choices=ACTIVITIES)

    args = parser.parse_args(argv)
    if args.repo is None and os.environ.get("IDEV_PRODUCT_REPO"):
        args.repo = Path(os.environ["IDEV_PRODUCT_REPO"])
    if args.cmd == "assess":
        result = assess(args.feature, args.activity, args.repo, args.cap)
        written = write_manifest(args.feature, result, args.repo)
        print(render(result, args.feature))
        if written is not None:
            print(f"MANIFEST {written}")
        return 0
    return merge(args.feature, args.activity, args.repo)


if __name__ == "__main__":
    raise SystemExit(main())
