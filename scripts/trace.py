#!/usr/bin/env python3
"""Validate, store, and render idev routing traces. No scores."""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from kind_agents import AGENTS  # noqa: E402
from product_sink import product_repo, sink_dir  # noqa: E402
import fingerprint  # noqa: E402
import safeyaml  # noqa: E402
import session_transcript  # noqa: E402
import workflow_spec  # noqa: E402


MODULES = ("conventions", "deliver", "verify", "ops", "handoff")
CLASSES = (
    "",
    "evidence",
    "coding",
    "java",
    "identity",
    "config",
    "frontend",
    "landing",
    "docs",
    "specials",
)
STAGES = (
    "",
    "req-review",
    "req",
    "arch",
    "code",
    "test",
    "done",
    "ops",
    "verify-plan",
)
TIERS = ("", "P0", "P1", "P2")
SCENARIOS = ("", "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8")
SHORT_SCENARIOS = ("S2", "S3", "S5", "S8")
CHECKS = ("", "PASS", "FAIL", "skipped")
KINDS = ("route", "gate", "stop", "refuse", "handoff", "call", "open", "delegate", "model")
CALL_KINDS = ("script", "module", "skill", "repo", "tool", "agent", "model")
# Conductor-kept steps use the same word workflow.py prints: "DELEGATE none".
DELEGATE_CHOICES = AGENTS + ("none", "-")
INVOKE_HOW = ("explicit", "alias", "implicit", "continuation")
DURATION = re.compile(r"^\d+(\.\d+)?$")
ITEM_KEYS = (
    "kind",
    "module",
    "chose",
    "why",
    "name",
    "path",
    "args",
    "result",
    "target",
    "model",
    "from",
    "to",
    "thinking",
    "duration_s",
    "n",
    "do",
    "so",
)


def field(text: str, key: str) -> str:
    m = re.search(r"^[ \t]*" + re.escape(key) + r":\s*(.*)$", text, re.M)
    if not m:
        return ""
    return m.group(1).strip().strip('"').strip("'")


def block(text: str, heading: str) -> str:
    m = re.search(
        r"^" + re.escape(heading) + r":\s*(?:\[\]\s*)?\n(?P<body>(?:[ \t].*\n)*)",
        text,
        re.M,
    )
    return m.group("body") if m else ""


def maps_from_body(body: str) -> list[dict[str, str]]:
    if not body:
        return []
    chunks = re.split(r"(?m)^\s+-\s+", body)
    out: list[dict[str, str]] = []
    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk:
            continue
        item: dict[str, str] = {}
        for key in ITEM_KEYS:
            m = re.search(r"(?:^|[ \t])" + re.escape(key) + r":\s*(.*)$", chunk, re.M)
            if m:
                item[key] = m.group(1).strip().strip('"').strip("'")
        if item:
            out.append(item)
    return out


def dash_maps(text: str, heading: str) -> list[dict[str, str]]:
    return maps_from_body(block(text, heading))


def nested_block(text: str, heading: str) -> str:
    """Body under a nested key, stopping when indentation returns."""
    m = re.search(
        r"^(?P<indent>[ \t]*)" + re.escape(heading) + r":[ \t]*(?:\[\][ \t]*)?\s*$",
        text,
        re.M,
    )
    if not m:
        return ""
    base = len(m.group("indent"))
    rest = text[m.end() :]
    if rest.startswith("\n"):
        rest = rest[1:]
    lines: list[str] = []
    for line in rest.splitlines(keepends=True):
        if line.strip() == "":
            lines.append(line)
            continue
        lead = len(line) - len(line.lstrip(" \t"))
        if lead <= base:
            break
        lines.append(line)
    return "".join(lines)


def nested_maps(text: str, heading: str) -> list[dict[str, str]]:
    return maps_from_body(nested_block(text, heading))


def list_scalars(text: str, heading: str) -> list[str]:
    """Parse YAML list of scalars under heading (string items or - key: val maps skipped)."""
    body = block(text, heading)
    if not body:
        return []
    out: list[str] = []
    for line in body.splitlines():
        m = re.match(r"^\s+-\s+(.*)$", line)
        if not m:
            continue
        raw = m.group(1).strip()
        if re.match(r"^[A-Za-z_][\w]*:", raw):
            # map item handled elsewhere
            continue
        out.append(raw.strip('"').strip("'"))
    return out


def default_dir() -> Path:
    override = os.environ.get("IDEV_TRACE_DIR")
    if override:
        return Path(override)
    return sink_dir("traces", mkdir=True)


def read_text(src: str) -> str:
    if src == "-":
        return sys.stdin.read()
    return Path(src).read_text(encoding="utf-8")


def _invoke_errors(invoke: str) -> list[str]:
    errors: list[str] = []
    if not field(invoke, "trigger"):
        errors.append("invoke.trigger empty")
    if not field(invoke, "matched"):
        errors.append("invoke.matched empty")
    how = field(invoke, "how")
    if how and how not in INVOKE_HOW:
        errors.append("invoke.how unknown: %s" % how)
    skills_body = nested_block(invoke, "skills")
    if not skills_body.strip():
        return errors
    skills = maps_from_body(skills_body)
    n_raw = len(re.findall(r"(?m)^\s+-\s+\S", skills_body))
    if n_raw != len(skills) or any(not s.get("name") for s in skills):
        errors.append("invoke.skills item missing name")
    return errors


def _thinking_step_errors(thinking: str) -> list[str]:
    steps_body_m = re.search(
        r"^[ \t]*steps:\s*(?:\[\]\s*)?\n(?P<body>(?:[ \t].*\n)*)",
        thinking,
        re.M,
    )
    if not steps_body_m:
        return []
    fake = "steps:\n" + steps_body_m.group("body")
    errors: list[str] = []
    for item in dash_maps(fake, "steps"):
        if not item.get("do"):
            errors.append("thinking.steps item missing do")
        if not item.get("so"):
            errors.append("thinking.steps item missing so")
    return errors


def validate(text: str, *, for_append: bool = False) -> list[str]:
    errors: list[str] = []
    ver = field(text, "schema_version")
    if ver not in ("1", "2"):
        errors.append("schema_version must be 1 or 2")
    if for_append and ver == "1":
        errors.append("new traces must use schema_version 2 (v1 is read-only)")
    if not field(text, "at"):
        errors.append("at empty")
    if not field(text, "intent"):
        errors.append("intent empty")
    route = block(text, "route")
    if not route:
        errors.append("route block missing")
        return errors
    module = field(route, "module")
    if module not in MODULES:
        errors.append("route.module unknown: %s" % (module or "empty"))
    if not field(route, "why"):
        errors.append("route.why empty")
    klass = field(route, "convention_class")
    if klass not in CLASSES:
        errors.append("route.convention_class unknown: %s" % klass)
    stage = field(route, "stage")
    if stage not in STAGES:
        errors.append("route.stage unknown: %s" % stage)
    tier = field(route, "risk_tier")
    if tier not in TIERS:
        errors.append("route.risk_tier unknown: %s" % tier)
    scenario = field(route, "scenario")
    if scenario not in SCENARIOS:
        errors.append("route.scenario unknown: %s" % scenario)
    check = field(text, "check_feature")
    if check not in CHECKS:
        errors.append("check_feature unknown: %s" % check)
    for item in dash_maps(text, "rejected"):
        if item.get("module") and item["module"] not in MODULES:
            errors.append("rejected.module unknown: %s" % item["module"])
        if not item.get("why"):
            errors.append("rejected item missing why")
    for item in dash_maps(text, "decisions"):
        if item.get("kind") not in KINDS:
            errors.append("decisions.kind unknown: %s" % (item.get("kind") or "empty"))
        if not item.get("why"):
            errors.append("decisions item missing why")
        if not item.get("chose"):
            errors.append("decisions item missing chose")
        if item.get("kind") == "delegate" and item.get("chose") not in DELEGATE_CHOICES:
            errors.append("decisions.delegate unknown: %s" % (item.get("chose") or "empty"))

    if ver == "2":
        invoke = block(text, "invoke")
        if not invoke:
            errors.append("invoke block missing")
        else:
            errors.extend(_invoke_errors(invoke))
        thinking = block(text, "thinking")
        if not thinking:
            errors.append("thinking block missing")
        else:
            if not field(thinking, "summary"):
                errors.append("thinking.summary empty")
        for item in dash_maps(text, "calls"):
            if item.get("kind") not in CALL_KINDS:
                errors.append("calls.kind unknown: %s" % (item.get("kind") or "empty"))
            if not item.get("name"):
                errors.append("calls item missing name")
            if item.get("duration_s") and not DURATION.match(item["duration_s"]):
                errors.append("calls.duration_s not a number: %s" % item["duration_s"])
            if ("from" in item or "to" in item) and not (item.get("from") and item.get("to")):
                errors.append("calls.from and calls.to must both be set")
            if "model" in item and not item.get("model"):
                errors.append("calls.model empty")
            if "thinking" in item and not item.get("thinking"):
                errors.append("calls.thinking empty")
        if thinking:
            errors.extend(_thinking_step_errors(thinking))

    if ver == "2" and for_append:
        errors.extend(signoff_errors(text))
        errors.extend(workflow_spec.nudge_errors(
            field(block(text, "invoke"), "trigger"),
            field(text, "stop"),
            field(text, "next"),
        ))
    return errors


MARKS = ("sealed", "accepted", "aligned", "resolved")
# A repo call's result says what it read as often as what it wrote; only a write verb counts.
WRITE_MARK = re.compile(
    r"(?:写入|写上|填入|签入)\s*(?:sealed|accepted|aligned|resolved)\b"
    r"|\b(?:set|wrote|write|writes)\s+(?:sealed|accepted|aligned|resolved)\b",
    re.I,
)
GATE_MARK = {"accepted_req": "accepted", "accepted_arch": "accepted", "accepted_plan": "accepted",
             "aligned": "aligned", "resolved": "resolved"}


def machine_items(text: str, heading: str) -> list[dict[str, str]]:
    """Items of a block trace.py writes itself, every `key: value` kept."""
    out: list[dict[str, str]] = []
    for chunk in re.split(r"(?m)^\s+-\s+", block(text, heading)):
        item = {}
        for key, value in re.findall(r"(?m)^\s*([A-Za-z_]+):\s*(.*)$", chunk):
            item[key] = value.strip().strip('"').strip("'")
        if item:
            out.append(item)
    return out


def signoff_marks(text: str) -> list[str]:
    so = block(text, "signoff")
    if not so:
        return []
    listed = field(so, "marks") + " " + nested_block(so, "marks")
    return [m for m in MARKS if re.search(r"\b%s\b" % m, listed, re.I)]


def chat_confirmed(text: str) -> bool:
    return any(item.get("kind") == "call" and item.get("chose") == "chat-confirm-signoff"
               for item in dash_maps(text, "decisions"))


def mark_writes(text: str) -> list[str]:
    """Where the trace records that this round wrote a signoff mark.

    Only the parts that say what the round did count: a repo call whose
    result names a write of a mark, signoff.marks, and a gate the round
    recorded. A refusal, an excluded option, a reason that names a mark or a
    state read back is not a write, and no word elsewhere switches the check
    off.
    """
    found = []
    for item in dash_maps(text, "calls"):
        if item.get("kind") == "repo" and WRITE_MARK.search(item.get("result") or ""):
            found.append("calls: %s → %s" % (item.get("name") or "?", item["result"][:40]))
    marks = signoff_marks(text)
    if marks:
        found.append("signoff.marks: " + ",".join(marks))
    for item in machine_items(text, "recorded"):
        if item.get("mark"):
            found.append("recorded: %s %s" % (item.get("step") or "?", item["mark"]))
    return found


def signoff_errors(text: str) -> list[str]:
    """A round that wrote a mark, or took a chat confirmation, says who and with what words.

    A chat confirmation that ended up writing nothing keeps status none; the
    block still names the person and their words.
    """
    writes = mark_writes(text)
    asked = chat_confirmed(text)
    if not writes and not asked:
        return []
    so = block(text, "signoff")
    if not so and writes:
        return ["signoff block required when writing sealed/accepted/aligned/resolved (%s)" % "; ".join(writes)]
    if not so:
        return ["signoff block required after chat-confirm-signoff: by is the person, evidence their words;"
                " status: none if no field was written"]
    errors = []
    if writes and field(so, "status") not in ("recorded", "pending"):
        errors.append("signoff.status must be recorded|pending when writing marks (%s)" % "; ".join(writes))
    by = field(so, "by")
    if not by or by.lower() in ("agent", "ai", "idev", "bot") or by in AGENTS:
        errors.append("signoff.by must be a human id (not agent/ai)")
    if not field(so, "evidence"):
        errors.append("signoff.evidence empty")
    return errors


def _join(items, empty: str = "—") -> str:
    seq = list(items) if items is not None else []
    return "; ".join(seq) if seq else empty



def skills_line(invoke: str) -> str:
    if not invoke:
        return ""
    how = field(invoke, "how")
    parts = []
    for item in nested_maps(invoke, "skills"):
        bit = item.get("name") or "?"
        if item.get("why"):
            bit += "（%s）" % item["why"][:60]
        parts.append(bit)
    body = " · ".join(parts)
    if how and body:
        return "%s: %s" % (how, body)
    return body or how


def choices_line(text: str) -> str:
    parts = []
    for item in dash_maps(text, "decisions"):
        if item.get("kind") in ("delegate", "model"):
            parts.append("%s→%s" % (item.get("kind"), item.get("chose") or "?"))
    return " · ".join(parts)


def hops_line(calls: list[dict[str, str]]) -> str:
    parts = []
    n = 0
    for item in calls:
        if not (item.get("from") and item.get("to")):
            continue
        n += 1
        bit = "%s→%s" % (item["from"], item["to"])
        model = item.get("model") or (item.get("name") if item.get("kind") == "model" else "")
        if model:
            bit += " model=%s" % model[:40]
        note = item.get("thinking") or item.get("why") or ""
        if note:
            bit += " 「%s」" % str(note)[:50]
        if item.get("duration_s"):
            bit += " %ss" % item["duration_s"]
        if item.get("result"):
            bit += " → %s" % item["result"][:40]
        parts.append("%d.%s" % (n, bit))
    return " → ".join(parts)


def hop_rows(calls: list[dict[str, str]]) -> list[str]:
    """One block per hop so Thought and Observation stay readable."""
    rows = []
    n = 0
    for item in calls:
        if not (item.get("from") and item.get("to")):
            continue
        n += 1
        rows.extend(_one_hop(n, item))
    return rows


def _one_hop(n: int, item: dict[str, str]) -> list[str]:
    rows = ["%d. %s → %s" % (n, item["from"], item["to"])]
    note = " ".join(str(item.get("thinking") or item.get("why") or "").split())
    result = " ".join(str(item.get("result") or "").split())
    if note:
        rows.append("   why: %s" % note[:160])
    if result:
        rows.append("   result: %s" % result[:160])
    if item.get("duration_s"):
        rows.append("   %ss" % item["duration_s"])
    return rows


def _top(text: str, key: str) -> str:
    found = re.search(r"^" + re.escape(key) + r":\s*(.*)$", text, re.M)
    if not found:
        return ""
    return found.group(1).strip().strip('"').strip("'")


def path_segments(text: str) -> dict[str, str]:
    """Extract the actual runtime path pieces from one trace (no scores)."""
    route = block(text, "route")
    invoke = block(text, "invoke")
    thinking = block(text, "thinking")
    scenario = field(route, "scenario") or "S1"
    module = field(route, "module") or "?"
    stage = field(route, "stage")
    tier = field(route, "risk_tier")
    route_bits = [scenario, module]
    if stage:
        route_bits.append(stage)
    if tier:
        route_bits.append(tier)
    calls = dash_maps(text, "calls")
    call_parts = []
    for i, c in enumerate(calls, 1):
        bit = "%s:%s" % (c.get("kind") or "?", c.get("name") or "?")
        if c.get("args"):
            bit += "(%s)" % c["args"][:60]
        if c.get("result"):
            bit += "→%s" % c["result"][:40]
        call_parts.append("%d.%s" % (i, bit))
    step_parts = []
    if thinking:
        dos = re.findall(r"(?m)^[ \t]+do:\s*(.*)$", thinking)
        sos = re.findall(r"(?m)^[ \t]+so:\s*(.*)$", thinking)
        for i, do in enumerate(dos):
            so = sos[i] if i < len(sos) else ""
            do = do.strip().strip('"').strip("'")
            so = so.strip().strip('"').strip("'")
            step_parts.append("%d.%s→%s" % (i + 1, do[:50], so[:40] if so else ""))
    opened = list_scalars(text, "opened")
    rejected = dash_maps(text, "rejected")
    rej = ", ".join(i.get("module") or "?" for i in rejected)
    delegated = " · ".join(
        "%s %s#%s%s" % (d.get("agent") or "?", d.get("step") or "?", d.get("attempt") or "1",
                        " verify" if d.get("role") == "verifier" else "")
        for d in machine_items(text, "delegations")
    )
    return {
        "delegated": delegated,
        "feature": field(text, "feature") or "-",
        "trigger": field(invoke, "trigger") if invoke else "",
        "matched": field(invoke, "matched") if invoke else "",
        "route": " → ".join(route_bits),
        "why": field(route, "why") or "",
        "steps": " → ".join(step_parts) if step_parts else "",
        "calls": " → ".join(call_parts) if call_parts else "(none)",
        "skills": skills_line(invoke),
        "choices": choices_line(text),
        "hops": hops_line(calls),
        "react": _top(text, "react"),
        "opened": " · ".join(opened[:8]) if opened else "(none)",
        "rejected": rej or "(none)",
        "next": field(text, "next") or "",
        "stop": field(text, "stop") or "",
        "skeleton": "%s/%s" % (scenario, module) + (("/%s" % stage) if stage else ""),
    }


def path_oneline(seg: dict[str, str]) -> str:
    parts = []
    if seg.get("trigger"):
        parts.append("「%s」" % seg["trigger"][:40])
    parts.append(seg.get("route") or "?")
    if seg.get("choices"):
        parts.append(seg["choices"][:80])
    if seg.get("hops"):
        short = seg["hops"]
        if len(short) > 120:
            short = short[:117] + "..."
        parts.append("hops[%s]" % short)
    elif seg.get("calls") and seg["calls"] != "(none)":
        short = seg["calls"]
        if len(short) > 120:
            short = short[:117] + "..."
        parts.append("calls[%s]" % short)
    if seg.get("next"):
        parts.append("next:%s" % seg["next"][:40])
    return " → ".join(parts)


def render_path(text: str, *, name: str = "") -> str:
    seg = path_segments(text)
    lines = ["## 运行路径"]
    if name:
        lines.append("trace:    %s" % name)
    lines.append("feature:  %s" % seg["feature"])
    if seg["trigger"]:
        lines.append("trigger:  %s" % seg["trigger"])
    if seg["matched"]:
        lines.append("matched:  %s" % seg["matched"])
    lines.append("route:    %s" % seg["route"])
    if seg["why"]:
        lines.append("why:      %s" % seg["why"])
    lines.append("skills:   %s" % (seg["skills"] or "(none)"))
    lines.append("choices:  %s" % (seg["choices"] or "(none)"))
    lines.append("hops:     %s" % (seg["hops"] or "(none)"))
    if seg.get("react"):
        lines.append("react:    %s" % seg["react"])
    traced = hop_rows(dash_maps(text, "calls"))
    if traced:
        lines.append("追踪:")
        lines.extend("  " + row for row in traced)
    if seg["steps"]:
        lines.append("steps:    %s" % seg["steps"])
    lines.append("calls:    %s" % seg["calls"])
    if seg["delegated"]:
        lines.append("delegated: %s" % seg["delegated"])
    lines.append("opened:   %s" % seg["opened"])
    if seg["rejected"] and seg["rejected"] != "(none)":
        lines.append("rejected: %s" % seg["rejected"])
    if seg["stop"]:
        lines.append("stop:     %s" % seg["stop"])
    if seg["next"]:
        lines.append("next:     %s" % seg["next"])
    lines.append("")
    lines.append("一行: %s" % path_oneline(seg))
    return "\n".join(lines)


def cmd_path(path: str | None) -> int:
    if path:
        pth = Path(path)
        text = read_text(str(pth))
        name = pth.name
    else:
        files = listed_traces(default_dir())
        if not files:
            print("no traces", file=sys.stderr)
            return 1
        pth = files[-1]
        text = pth.read_text(encoding="utf-8")
        name = pth.name
    errors = validate(text)
    if errors:
        for e in errors:
            print("FAIL  " + e, file=sys.stderr)
        return 1
    print(render_path(text, name=name))
    return 0


def cmd_paths(limit: int) -> int:
    files = listed_traces(default_dir())
    if not files:
        print("no traces")
        return 0
    print("| trace | skeleton | 一行路径 |")
    print("|-------|----------|----------|")
    for path in files[-limit:]:
        text = path.read_text(encoding="utf-8")
        seg = path_segments(text)
        one = path_oneline(seg).replace("|", "/")
        print("| %s | %s | %s |" % (path.name, seg["skeleton"], one))
    return 0


def cmd_path_stats(limit: int) -> int:
    from collections import Counter

    files = listed_traces(default_dir())[-limit:]
    if not files:
        print("no traces")
        return 0
    skel = Counter()
    call0 = Counter()
    hows = Counter()
    deleg = Counter()
    issued = Counter()
    models = Counter()
    handoff = Counter()
    tools = Counter()
    for path in files:
        text = path.read_text(encoding="utf-8")
        seg = path_segments(text)
        skel[seg["skeleton"]] += 1
        calls = dash_maps(text, "calls")
        if calls:
            c0 = "%s:%s" % (calls[0].get("kind") or "?", calls[0].get("name") or "?")
            call0[c0] += 1
        else:
            call0["(none)"] += 1
        how = field(block(text, "invoke"), "how")
        if how:
            hows[how] += 1
        for item in dash_maps(text, "decisions"):
            if item.get("kind") == "delegate":
                deleg[item.get("chose") or "?"] += 1
        for item in machine_items(text, "delegations"):
            issued[item.get("agent") or "?"] += 1
        for item in calls:
            if item.get("kind") == "model":
                models[item.get("model") or item.get("name") or "?"] += 1
            if item.get("from") and item.get("to"):
                handoff["%s→%s" % (item["from"], item["to"])] += 1
                if str(item.get("from")).startswith("react:"):
                    tools[str(item.get("to") or "?")] += 1
    print("## path-stats (last %d)" % len(files))
    print("### route skeleton")
    for k, n in skel.most_common():
        print("- %s × %d" % (k, n))
    print("### first call")
    for k, n in call0.most_common(15):
        print("- %s × %d" % (k, n))
    print("### skill how")
    _print_counts(hows)
    print("### delegate")
    _print_counts(deleg)
    print("### delegated (from records)")
    _print_counts(issued)
    print("### model call")
    _print_counts(models)
    print("### handoff")
    _print_counts(handoff, limit=15)
    print("### tool hop")
    _print_counts(tools, limit=15)
    print("")
    print("用途: 看哪条场景/模块/首调用最热，以及技能入口、委派、模型与组件跳有没有被记下来。无分数。")
    return 0


def _print_counts(counter, limit: int = 10) -> None:
    if not counter:
        print("- (none)")
        return
    for k, n in counter.most_common(limit):
        print("- %s × %d" % (k, n))


def render(text: str) -> str:
    route = block(text, "route")
    bits = [field(route, "module"), field(route, "stage"), field(route, "risk_tier")]
    route_line = " / ".join(b for b in bits if b)
    invoke = block(text, "invoke")
    scenario = field(route, "scenario") or "S1"
    if scenario in SHORT_SCENARIOS:
        rows = [
            ("trigger", field(invoke, "trigger") if invoke else "—"),
            ("route", route_line or "—"),
            ("stop", field(text, "stop") or "—"),
            ("next", field(text, "next") or "—"),
        ]
    else:
        rejected = dash_maps(text, "rejected")
        rej = _join(
            "%s（%s）" % (i.get("module") or "?", i.get("why") or "") for i in rejected
        )
        decs = dash_maps(text, "decisions")
        dec = _join("%s→%s" % (i.get("kind"), i.get("chose")) for i in decs)
        thinking = block(text, "thinking")
        calls = dash_maps(text, "calls")
        call_line = _join(
            "%s:%s" % (i.get("kind") or "?", i.get("name") or "?") for i in calls
        )
        opened = list_scalars(text, "opened")
        opened_line = _join(opened)
        seg = path_segments(text)
        rows = [
            ("intent", field(text, "intent") or "—"),
            ("feature", field(text, "feature") or "—"),
            ("trigger", field(invoke, "trigger") if invoke else "—"),
            ("matched", field(invoke, "matched") if invoke else "—"),
            ("skills", seg["skills"] or "—"),
            ("route", route_line or "—"),
            ("why", field(route, "why") or "—"),
            ("rejected", rej),
            ("thinking", field(thinking, "summary") if thinking else "—"),
            ("calls", call_line),
            ("hops", seg["hops"] or "—"),
            ("opened", opened_line),
            ("conventions", field(route, "convention_class") or "—"),
            ("decisions", dec),
            ("stop", field(text, "stop") or "—"),
            ("check", field(text, "check_feature") or "skipped"),
            ("next", field(text, "next") or "—"),
        ]
    lines = ["## idev-trace", "| 项 | 值 |", "|----|----|"]
    for k, v in rows:
        lines.append("| %s | %s |" % (k, (v or "—").replace("|", "/")))
    return "\n".join(lines)


def next_path(folder: Path, when: dt.datetime, tries: int = 999) -> Path:
    """Reserve the next free YYYYMMDD-NNN name, atomically.

    Globbing for the highest number and adding one is a race: two rounds
    appended in the same moment both saw 002, both computed 003, and the
    second write erased the first — silently, because each one reported the
    name it thought it had written. O_EXCL makes the reservation the same
    operation as the check, so the loser gets 004 instead of nothing.

    The file is created empty; the caller writes into the reserved name.
    """
    folder.mkdir(parents=True, exist_ok=True)
    prefix = when.strftime("%Y%m%d")
    existing = sorted(folder.glob(prefix + "-*.yaml"))
    n = 1
    if existing:
        last = existing[-1].stem.split("-")[-1]
        try:
            n = int(last) + 1
        except ValueError:
            n = len(existing) + 1
    for _ in range(tries):
        candidate = folder / ("%s-%03d.yaml" % (prefix, n))
        try:
            os.close(os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
            return candidate
        except FileExistsError:
            n += 1
    raise SystemExit(f"BLOCKED no free trace name under {folder} after {tries} tries")


def cmd_check(path: str) -> int:
    text = read_text(path)
    errors = validate(text)
    if field(text, "schema_version") == "2":
        errors += signoff_errors(text)
    if errors:
        for e in errors:
            print("FAIL  " + e)
        print("%d FAIL" % len(errors))
        return 1
    print("PASS  trace schema")
    print("0 FAIL")
    return 0


def cmd_render(path: str) -> int:
    text = read_text(path)
    errors = validate(text)
    if errors:
        for e in errors:
            print("FAIL  " + e, file=sys.stderr)
        return 1
    print(render(text))
    return 0


def _quote(value: str) -> str:
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return '"%s"' % escaped


def _format_calls(items: list[dict[str, str]]) -> str:
    lines = ["calls:"]
    for item in items:
        lines.append("  - kind: %s" % (item.get("kind") or "tool"))
        for key in ITEM_KEYS:
            if key != "kind" and item.get(key):
                lines.append("    %s: %s" % (key, _quote(item[key])))
    return "\n".join(lines) + "\n"


def _replace_calls(text: str, block: str) -> str:
    pattern = re.compile(r"^calls:\s*(?:\[\]\s*)?\n(?:[ \t].*\n)*", re.M)
    if pattern.search(text):
        return pattern.sub(block, text, count=1)
    if not text.endswith("\n"):
        text += "\n"
    return text + block


def merge_react(text: str) -> tuple[str, str]:
    """Copy hops from a loop file named by a top-level `react:` path into calls."""
    found = re.search(r"^react:\s*(.+)$", text, re.M)
    if not found:
        return text, ""
    raw = found.group(1).strip().strip('"').strip("'")
    path = Path(raw)
    if not path.is_file():
        return text, "react file missing: %s" % raw
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from react_loop import calls_from_file

    fresh = calls_from_file(path)
    have = {(item.get("name"), item.get("why"), item.get("result")) for item in dash_maps(text, "calls")}
    added = [item for item in fresh if (item.get("name"), item.get("why"), item.get("result")) not in have]
    if not added:
        return text, ""
    merged = list(dash_maps(text, "calls")) + added
    return _replace_calls(text, _format_calls(merged)), ""


def _idev_bin() -> str:
    import idev_bin

    return idev_bin.path() or ""


def merge_audit_export(text: str) -> tuple[str, str]:
    """Attach run→step→delegation actions from the audit chain when IDEV_RUN_ID is set.

    The audit row is the source of truth (written in the same TX as Apply).
    This only annotates the YAML projection; failure is a warning, not a block.
    """
    run_id = (os.environ.get("IDEV_RUN_ID") or "").strip()
    if not run_id:
        return text, ""
    idev = _idev_bin()
    if not idev:
        return text, "idev binary missing; skipped audit export merge"
    import subprocess

    try:
        proc = subprocess.run(
            [idev, "audit", "export", "--run", run_id, "--format", "jsonl"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return text, "audit export failed: %s" % exc
    if proc.returncode != 0:
        return text, "audit export exit %s: %s" % (
            proc.returncode,
            (proc.stderr or proc.stdout or "").strip()[:200],
        )
    actions: list[str] = []
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            import json

            row = json.loads(line)
        except ValueError:
            continue
        act = str(row.get("action") or "")
        step = str(row.get("step_id") or "")
        if act:
            actions.append("%s%s" % (act, ("@" + step) if step else ""))
    if not actions:
        return text, ""
    note = "audit_export: " + " → ".join(actions)
    if "audit_export:" in text:
        return text, ""
    if not text.endswith("\n"):
        text += "\n"
    text += "notes:\n  - %s\n" % note
    return text, ""


def _when(value) -> dt.datetime | None:
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.astimezone()
    try:
        when = dt.datetime.fromisoformat(str(value or "").strip())
    except ValueError:
        return None
    return when if when.tzinfo else when.astimezone()


def previous_until(folder: Path) -> dt.datetime | None:
    """Where the last stored trace's round ended, so no record lands in two traces."""
    for path in reversed(listed_traces(folder)):
        text = path.read_text(encoding="utf-8", errors="replace")
        when = _when(field(block(text, "round"), "until")) or _when(field(text, "at"))
        if when is not None:
            return when
    return None


def round_facts(repo: Path, since: dt.datetime | None, until: dt.datetime) -> tuple[list[dict], list[dict]]:
    """The delegation records and step records that landed in (since, until]."""
    import record_paths  # noqa: PLC0415
    from workflow_spec import gate_type  # noqa: PLC0415

    def inside(when: dt.datetime | None) -> bool:
        return when is not None and (since is None or when > since) and when <= until

    def load(path: Path) -> dict | None:
        # safeyaml: one broken record must not take down the whole view —
        # a timeline that raises on the third record of twenty is useless
        # exactly when you need it most.
        data = safeyaml.mapping(path)
        return data if isinstance(data, dict) else None
    pairs = []
    for pattern in record_paths.REPO_GLOBS:
        for path in repo.glob(pattern):
            record = None if path.name.endswith(".example.yaml") else load(path)
            if record is not None:
                pairs.append((path, record))
    delegations = []
    for path, record in record_paths.distinct(pairs):
        when = _when(record.get("at")) or dt.datetime.fromtimestamp(path.stat().st_mtime).astimezone()
        if inside(when):
            delegations.append((when, {
                "agent": str(record.get("agent") or ""),
                "feature": str(record.get("feature") or ""),
                "step": str(record.get("step") or ""),
                "attempt": str(record.get("attempt") or 1),
                "role": "verifier" if record_paths.is_verification(record) else "writer",
                "status": str((record.get("report") or {}).get("status") or ""),
                "record": path.relative_to(repo).as_posix(),
            }))
    recorded = []
    for run_path in sorted([*repo.glob("docs/task/*/workflow/run.yaml"), *repo.glob(".idev/task/*/workflow/run.yaml")]):
        run = load(run_path) or {}
        for step in run.get("steps") or []:
            if not isinstance(step, dict) or not step.get("status") or not inside(_when(step.get("at"))):
                continue
            signed = step.get("signoff") if isinstance(step.get("signoff"), dict) else {}
            delegated = step.get("delegated") if isinstance(step.get("delegated"), dict) else {}
            auto = step.get("auto") if isinstance(step.get("auto"), dict) else {}
            gate = step.get("kind") == "human.gate" and step.get("status") == "PASS" and signed.get("by")
            verification = step.get("verification") if isinstance(step.get("verification"), dict) else {}
            recorded.append((_when(step.get("at")), {
                "feature": str(run.get("feature") or run_path.parent.parent.name),
                "step": str(step.get("id") or ""),
                "kind": str(step.get("kind") or ""),
                "status": str(step["status"]),
                "evidence": str(step.get("evidence") or "").strip(),
                "verify_evidence": str(verification.get("evidence") or "").strip(),
                "by": str(signed.get("by") or delegated.get("agent") or "conductor"),
                "mark": GATE_MARK.get(gate_type(step), "") if gate else "",
                # An AUTO-passed gate is a machine checkpoint, not a person's
                # signoff: recorded as GATE_AUTO so audits count it, and so
                # signoff_errors never mistakes it for a missing by.
                "auto_stage": str(auto.get("stage") or ""),
                "run": run_path.relative_to(repo).as_posix(),
            }))
    by_time = lambda pair: pair[0]  # noqa: E731
    return [d for _, d in sorted(delegations, key=by_time)], [r for _, r in sorted(recorded, key=by_time)]


def _scalar(value: str) -> str:
    return value if re.fullmatch(r"[\w./@+-]+", value) else _quote(value)


DELEGATION_KEYS = ("agent", "feature", "step", "attempt", "role", "status", "record")
RECORDED_KEYS = (
    "feature", "step", "kind", "status", "evidence", "verify_evidence", "by", "mark", "run",
)


def _items_block(heading: str, items: list[dict], keys: tuple[str, ...]) -> str:
    if not items:
        return "%s: []\n" % heading
    lines = ["%s:" % heading]
    for item in items:
        lead = "  - "
        for key in keys:
            if item.get(key):
                lines.append("%s%s: %s" % (lead, key, _scalar(str(item[key]))))
                lead = "    "
    return "\n".join(lines) + "\n"


def _replace_block(text: str, heading: str, body: str) -> str:
    pattern = re.compile(r"^%s:.*\n(?:[ \t].*\n)*" % re.escape(heading), re.M)
    if pattern.search(text):
        return pattern.sub(lambda _: body, text, count=1)
    return text + body


def attach_round(text: str, folder: Path) -> tuple[str, str]:
    """Write what the round delegated and recorded, from the records themselves.

    The conductor writes intent, why and thinking. Delegations come from the
    delegation records and recorded steps from run.yaml, over the time since
    the last trace, so a round with no trace of its own is not lost: the next
    trace carries it. A gate the round recorded fills an absent signoff.
    """
    repo = product_repo()
    if repo is None:
        return text, ""
    since, until = previous_until(folder), dt.datetime.now().astimezone()
    try:
        delegations, recorded = round_facts(repo, since, until)
    except ImportError as exc:
        return text, "delegations and recorded steps not attached: %s" % exc
    window = "round:\n%s  until: %s\n" % (
        "  since: %s\n" % _quote(since.isoformat(timespec="seconds")) if since else "",
        _quote(until.isoformat(timespec="seconds")),
    )
    text = _replace_block(text, "round", window)
    text = _replace_block(text, "delegations", _items_block("delegations", delegations, DELEGATION_KEYS))
    text = _replace_block(text, "recorded", _items_block("recorded", recorded, RECORDED_KEYS))
    gates = [r for r in recorded if r.get("mark")]
    if gates and field(block(text, "signoff"), "status") in ("", "none"):
        text = _replace_block(text, "signoff", "signoff:\n  status: recorded\n  marks: [%s]\n  by: %s\n  evidence: %s\n" % (
            ", ".join(sorted({g["mark"] for g in gates})),
            _scalar(", ".join(sorted({g["by"] for g in gates}))),
            _scalar("; ".join("%s#%s.signoff" % (g["run"], g["step"]) for g in gates)),
        ))
    return text, ""


HANDOFF_ROUNDS = 100
# Below this many rounds no budget check can fire: serial_reads needs six
# rounds carrying a read, a streak needs nine. Holding off is not skipping
# the check — it is not paying for one that cannot have a verdict yet.
BUDGET_FROM_ROUND = 6

# resume_pack caps: pointers are kept by count, never by token — the
# no-token-budget decision (proposal 20261102) stands. The reads ledger is
# copied as {step, span, sha256} rows, body text never (disk replays it);
# timeline pointers are last-N, matching read_ledger's newest-first style.
RESUME_READ_LIMIT = 40
RESUME_EVENT_LIMIT = 20


def resume_pack(text: str, rounds: int, ctx: int) -> Path | None:
    """Assemble the ticket's structured resume bundle, or None when it can't.

    Proposal 20261117-agent-loop-enhancement B2: the HANDOFF line tells the
    person a fresh session can pick up from the ticket, but until now the
    fresh session had to re-read the whole ticket to know where "the stage"
    is. This bundle is the mechanism that sentence promised — and it is
    assembly, not summarization: every field is an existing structured
    store (run.yaml, reads.yaml, timeline, delegation records) copied or
    pointed at, never generated. Zero LLM text.

    Why failures return None instead of raising: this runs inside
    `trace.sh append`, a write point that fires every round. The
    merge_facts rule applies — a helper that could turn a writable trace
    into a failing one would be a net loss. A bundle is optional; the
    trace is not.
    """
    try:
        import doc_home
        import read_ledger

        feature = field(text, "feature") or ""
        if not feature or feature == "-":
            return None
        repo = product_repo()
        if repo is None:
            return None
        ticket = doc_home.homes(repo, feature)["task"]
        run_path = ticket / "workflow" / "run.yaml"
        if not run_path.is_file():
            return None
        # run.yaml is conductor-written, but resume is best-effort by
        # contract: a broken run reads as "no bundle", never a failed trace.
        # mapping() also answers "is it a mapping" — the unparsable test
        # file ("steps: [") must land here too, not produce a bundle from {}.
        run = safeyaml.mapping(run_path)
        if run is None:
            return None
        steps = run.get("steps") or []
        open_ids = [
            str(step.get("id")) for step in steps
            if isinstance(step, dict) and not step.get("status")
        ]
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import workflow as wf

        prior: dict[str, str] = {}
        for step_id in open_ids:
            record = wf.latest_delegation(run_path, step_id)
            if record:
                prior[step_id] = wf.prior_failure(run_path, record)
        reads = read_ledger.load(ticket)[-RESUME_READ_LIMIT:]
        bundle: dict = {
            "schema_version": 1,
            "feature": feature,
            "rounds": rounds,
            "ctx_last_round": ctx,
            "handoff_note": handoff_line(text, rounds, ctx),
            "open": open_ids,
            "progress": _progress_of(run),
            "prior_failures": prior,
            "reads": reads,
        }
        events = _resume_events(repo, feature)
        if events:
            bundle["timeline_events"] = events
        dest = ticket / "workflow" / "resume.yaml"
        dest.parent.mkdir(parents=True, exist_ok=True)
        # safeyaml.dump renders this bundle byte-identically to the old
        # yaml_mod.safe_dump(..., sort_keys=False, default_flow_style=False).
        dest.write_text(safeyaml.dump(bundle), encoding="utf-8")
        return dest
    except Exception:
        return None


def _progress_of(run: dict) -> str:
    total = len(run.get("steps") or [])
    closed = sum(
        1 for step in (run.get("steps") or [])
        if isinstance(step, dict) and step.get("status")
    )
    open_ids = [
        str(step.get("id")) for step in (run.get("steps") or [])
        if isinstance(step, dict) and not step.get("status")
    ]
    tail = " open=" + ",".join(open_ids) if open_ids else ""
    return "PROGRESS closed=%d/%d%s" % (closed, total, tail)


def _resume_events(repo: Path, feature: str) -> list[dict]:
    """Last timeline pointers for this feature, newest facts only.

    structured_retain keeps invoke/decisions/delegations/recorded under
    .idev/timeline/ (product) or state/timeline/ (kernel). The bundle takes
    pointers — the source trace name plus a fact, never a body: disk
    replays the bodies, and the bundle only says where they are.
    """
    try:
        base = (repo / ".idev" / "timeline") if repo is not None else None
        if base is None:
            return []
        path = base / ("%s.yaml" % re.sub(r"[^\w.-]+", "_", feature))
        if not path.is_file():
            return []
        data = safeyaml.mapping(path) or {}
        events = [e for e in (data.get("events") or []) if isinstance(e, dict)]
        keep: list[dict] = []
        for event in reversed(events[-RESUME_EVENT_LIMIT:]):
            keep.append({
                "source": str(event.get("_source") or ""),
                "recorded": [
                    str(row) for row in (event.get("recorded") or [])
                    if isinstance(row, (str, dict))
                ],
                "delegations": len(event.get("delegations") or []),
            })
        return keep
    except Exception:
        return []


def session_rounds() -> tuple[int, int]:
    """This session's assistant rounds, and the context size of the last one.

    The lookup lives in lib/session_transcript.py so the folder-name rule —
    slashes and dots both become dashes — has one home. Only the round count
    decides whether a HANDOFF prints: a round count is something a person can
    check by hand, a token count is not. The size rides along to be shown.

    `IDEV_NO_SESSION_PROBE=1` answers "no session" instead of looking. Both
    things this gates — the HANDOFF line and the turn-budget WARN — describe
    the session that ran the command, not what the command did, so a
    byte-for-byte recording must not contain them: `rounds=` changes between
    two runs a minute apart, and whether the lines appear at all depends on
    how long someone's session happened to be. normalize.py cannot fix that
    by substitution, because the problem is the line existing, not its value.
    """
    if os.environ.get("IDEV_NO_SESSION_PROBE") == "1":
        return 0, 0
    return session_transcript.session()


def stage_of(text: str) -> str:
    """The route.stage this trace carried, or "" (observation only)."""
    route = block(text, "route")
    return field(route, "stage") or ""


def _instrument_observation(text: str, repo) -> None:
    """INSTRUMENT / INSTRUMENT_CLEARED lines (observation only).

    A round whose delegations include ops.instrument prints how many
    instruments are still active — the trace is where a person sees the
    channel is open before it is forgotten. Nothing here may fail the
    append (merge_facts rule: a helper that could fail cannot run here).
    """
    try:
        delegated = list(machine_items(text, "delegations"))
    except Exception:
        return
    if not any(str(d.get("step") or "") for d in delegated):
        # No step info in the delegations block — nothing to key on.
        pass
    feature = field(text, "feature")
    if not feature or feature == "-" or repo is None:
        return
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import instrument  # noqa: WPS433 — same lazy pattern as check-feature

        for d in delegated:
            if "instrument" not in str(d.get("step") or ""):
                continue
            path = instrument.ledger_path(feature, repo)
            if not path.is_file():
                print("INSTRUMENT %s ledger 不在——本步没落台账，查委派留痕" % feature)
                return
            data = instrument.load(path, feature)
            items = [i for i in (data.get("items") or []) if isinstance(i, dict)]
            active = [i for i in items if str(i.get("status")) == "active"]
            if active:
                print("INSTRUMENT %s active=%d —— 有界通道开着，收尾前必须清零"
                      % (feature, len(active)))
            else:
                print("INSTRUMENT_CLEARED %s 全 removed" % feature)
            return
    except Exception:
        # Observation only: an unreadable ledger is a finding for the
        # cleanup gate, not for the trace append.
        return


def _previous_stage(feature: str, current: str) -> str:
    """The stage of the most recent earlier trace for this feature.

    Reads the trace folder the way `last` does; any read error means "no
    previous" — this is an observation, never a failure path (merge_facts
    rule: a helper must not turn a writable trace into a failing one).
    """
    if not feature or feature == "-":
        return ""
    try:
        # The writer honours IDEV_TRACE_DIR via default_dir(); reading the
        # sink instead made the two sides disagree under that override, so
        # a stage flip could never be seen.
        folder = default_dir()
        candidates = sorted(folder.glob("*.yaml"))
        # The trace for THIS append is already on disk (the file is written
        # before the closing prints); the "previous" is the one before it.
        for path in reversed(candidates[:-1]):
            try:
                earlier = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if field(earlier, "feature") != feature:
                continue
            return stage_of(earlier)
    except Exception:
        return ""
    return ""


def handoff_line(text: str, rounds: int, ctx: int) -> str:
    feature = field(text, "feature") or "-"
    route = block(text, "route")
    stage = field(route, "stage") or "-"
    size = " ctx=%d" % ctx if ctx else ""
    return (
        "HANDOFF rounds=%d%s feature=%s stage=%s"
        " — 证据已落盘。要新开会话就从这张票的 stage 接着跑，不必重述本轮。"
        "这不是停点，同一轮可以接着做。" % (rounds, size, feature, stage)
    )


# A session whose context passes this gets a line on every append. Measured
# 2026-12-07 across thirty sessions: the median step went from 7.0s under 50k
# tokens to 11.2s above 400k, so context alone is a slow rise. What a large
# context does make expensive is the long step — a step writing 8k tokens or
# more took a median 125s — because everything that step rereads is context.
# Round count (HANDOFF_ROUNDS) says how long a session has run; this says how
# heavy it is.
CONTEXT_FULL = 200_000


def checkpoint_line(feature: str, repo: Path | None) -> str:
    """Assemble the compression checkpoint and name it. "" on any failure.

    Called only when the context passes CONTEXT_FULL. This is assembly from
    stores that already exist, so it runs without asking; a failure stays a
    warning because append must not become a gate (merge_facts rule).
    """
    name = (feature or "").strip()
    if not name or name == "-" or repo is None:
        return ""
    script = Path(__file__).resolve().parent / "context-budget.py"
    if not script.is_file():
        return ""
    try:
        proc = subprocess.run(
            [sys.executable, str(script), "assemble", "--feature", name, "--repo", str(repo)],
            capture_output=True, text=True, timeout=60, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    dest = (proc.stdout or "").strip().splitlines()
    if not dest:
        return ""
    return (
        "CHECKPOINT %s — 新窗口先读这份；只装配既有账本，不生成摘要。"
        % dest[-1].removeprefix("wrote ")
    )


def context_line(ctx: int, rounds: int) -> str:
    """The context reminder: not a stop, and not a second HANDOFF."""
    return (
        "CONTEXT_FULL ctx=%d rounds=%d"
        " — 上下文超过 %dk。先跑 scripts/context-budget.py assemble 把基线、阶段、"
        "open 步与未决 finding 落到 workflow/checkpoint.yaml；一次性的分析、大批量读取"
        "放进子 agent，只带回结论；长输出分段写；这不是停点。"
        % (ctx, rounds, CONTEXT_FULL // 1000)
    )


TRIGGER_RE = re.compile(r"(?m)^(?P<indent>[ \t]+)trigger:[ \t]*(?P<value>.*)$")
TRIGGER_LIMIT = 200


def _one_line(words: str, limit: int = TRIGGER_LIMIT) -> str:
    """The person's words as one safe double-quoted scalar.

    First line only, clipped, with backslashes and quotes escaped. A trigger
    is what set this round off, not a transcript of it — and a newline or a
    stray quote written straight into the yaml would turn a trace that could
    be written into one that cannot.
    """
    spoken = words.strip()
    line = spoken.splitlines()[0].strip() if spoken else ""
    if len(line) > limit:
        line = line[:limit].rstrip() + "…"
    return '"%s"' % line.replace("\\", "\\\\").replace('"', '\\"')


def merge_facts(text: str) -> str:
    """Fill invoke.trigger from the person's own words when it is still empty.

    The trigger is those words verbatim and the transcript already holds them,
    so the conductor typing them out again is output cost and nothing else —
    the largest single field in a trace, on every round.

    Judgements are never filled. route.why, invoke.matched and
    thinking.summary stay the conductor's: a trace whose reasoning a script
    wrote records nothing. This is the same line attach_round draws when it
    says the conductor writes intent, why and thinking.

    This runs on every round, so it must not be able to turn a writable trace
    into a failing one. The filled text is kept only when it validates no
    worse than what came in, and any surprise leaves the text alone.
    """
    try:
        invoke = block(text, "invoke")
        if not invoke or field(invoke, "trigger"):
            return text
        match = TRIGGER_RE.search(text)
        if not match:
            return text
        words = session_transcript.last_prompt(session_transcript.newest())
        if not words.strip():
            return text
        filled = "%s%strigger: %s%s" % (
            text[:match.start()], match.group("indent"), _one_line(words), text[match.end():],
        )
        if len(validate(filled, for_append=True)) <= len(validate(text, for_append=True)):
            return filled
    except Exception:
        return text
    return text


KERNEL_ROOT = Path(__file__).resolve().parents[1]
OPENED_LIMIT = 40
READ_PATH_KEYS = ("file_path", "path", "filePath", "notebook_path")


def _kernel_relative(raw: str) -> str:
    """The path as a kernel-relative page, or "" when it is not one.

    Whether a file sits under the kernel is a path comparison — a fact. It is
    the one filter applied here, because cold-start-size.py reads `opened` to
    say how often a kernel page is really needed, and a product source file
    tells it nothing.
    """
    text = raw.strip()
    if not text:
        return ""
    try:
        resolved = Path(text).expanduser().resolve()
        return resolved.relative_to(KERNEL_ROOT).as_posix()
    except (OSError, ValueError):
        return ""


def merge_opened(text: str, folder: Path) -> str:
    """List the kernel pages this round opened, from the transcript itself.

    A conductor writing this by hand under-reports: the kernel's own SKILL.md
    shows `opened` on 17% of rounds, which is not what happened. Reading a
    file is a fact, so it can be filled.

    `calls[]` is deliberately *not* filled the same way. Deciding whether a
    shell command counts as a call, and under which kind, is a judgement —
    and a trace is an audit record, so a wrong entry is worse than a missing
    one. 「不准伪造调用」 means the conductor still writes calls.

    Only an absent or empty list is filled, and any surprise leaves the text
    alone: this runs on every round.
    """
    try:
        if block(text, "opened").strip():
            return text
        uses = session_transcript.tool_uses(
            session_transcript.newest(), previous_until(folder),
            dt.datetime.now().astimezone(),
        )
        pages: list[str] = []
        for name, raw in uses:
            if name not in ("Read", "NotebookRead"):
                continue
            for key in READ_PATH_KEYS:
                page = _kernel_relative(str(raw.get(key) or ""))
                if page and page not in pages:
                    pages.append(page)
                    break
        if not pages:
            return text
        body = "opened:\n" + "".join(
            "  - %s\n" % _scalar(page) for page in pages[:OPENED_LIMIT]
        )
        filled = _replace_block(text, "opened", body)
        if len(validate(filled, for_append=True)) <= len(validate(text, for_append=True)):
            return filled
    except Exception:
        return text
    return text


def merge_reads(folder: Path, text: str) -> list[str]:
    """Fold whole-file Reads of this round into the ticket's reads ledger.

    Proposal 20261117-agent-loop-enhancement D2, grilling 3a: the ledger
    (workflow/reads.yaml) records context-stage loads and delegation
    must-read pages, but an ordinary Read of a project file left no row —
    so the next attempt replayed without knowing what the last hand had
    actually read. The transcript already holds the fact.

    The line this module must not cross is the one the 20261102 grilling
    drew for calls[]: a span and a sha256 are facts, "was it understood" is
    a judgement and stays out. Facts it records, and only these:

    - whole-file Reads only (no offset/limit on the tool input — a partial
      read cannot name a span without guessing, and a missed entry costs
      less than a wrong one);
    - ticket-repo files only (read_ledger refuses spans outside the repo,
      so an outside row could never replay anyway);
    - only rows the ledger does not already have (this fills gaps, it does
      not rewrite history);
    - a fresh digest per read, because the ledger's sha256 is what makes
      replay honest.

    Best effort like the rest of this family: no transcript, no usable
    step context, no recognition — the function says nothing and nothing
    fails. The returned list is what it noted, for the caller that wants
    to say so.
    """
    try:
        import doc_home
        import read_ledger

        feature = field(text, "feature") or ""
        step = _reads_step(text)
        if not feature or feature == "-" or not step:
            return []
        repo = product_repo()
        if repo is None:
            return []
        ticket = doc_home.homes(repo, feature)["task"]
        uses = session_transcript.tool_uses(
            session_transcript.newest(), previous_until(folder),
            dt.datetime.now().astimezone(),
        )
        known = {
            (str(row.get("step")), str(row.get("span")))
            for row in read_ledger.load(ticket)
        }
        noted: list[str] = []
        for name, raw in uses:
            if name != "Read":
                continue
            if raw.get("offset") is not None or raw.get("limit") is not None:
                continue  # a partial read cannot name a span without guessing
            path_raw = str(raw.get("file_path") or "").strip()
            if not path_raw:
                continue
            try:
                full = Path(path_raw).expanduser().resolve()
            except OSError:
                continue
            try:
                rel = full.relative_to(repo.resolve())
            except ValueError:
                continue  # outside the ticket's repo: read_ledger would refuse the span anyway
            if not full.is_file():
                continue
            # splitlines(), the same line count read_ledger replays
            # with — a trailing newline must not invent a phantom last line.
            total = len(full.read_text(encoding="utf-8", errors="replace").splitlines())
            rel_posix = rel.as_posix()
            span = f"{rel_posix}:1:{total}"
            if (step, span) in known:
                continue
            digest = fingerprint.file_sha256(full)
            read_ledger.note(ticket, step, span, digest)
            known.add((step, span))
            noted.append(span)
        return noted
    except Exception:
        return []


def _reads_step(text: str) -> str:
    """The step this round's reads belong to, or "".

    A trace names its step nowhere directly; the machine blocks trace.py
    writes itself do. `recorded:` rows carry step ids (machine_items is
    that block's own parser), and a `next`-shaped delegation hint names
    the open step. When neither is there the honest answer is empty: a
    row with a guessed step is a wrong row in an audit ledger.
    """
    for row in machine_items(text, "recorded"):
        step = str(row.get("step") or "").strip()
        if step:
            return step
    match = re.search(r"(?m)^\s*(?:NEXT|DELEGATE)\s+(\S+)", text)
    if match:
        return match.group(1)
    return ""


def budget_line() -> str:
    """What turn-budget.py says about this session, as one line, or "".

    That judgement had no caller: it needed a transcript path handed to it,
    and nobody goes digging in ~/.claude/projects. Running it where the round
    is already being written closes that gap. A warning, never a block —
    「不为观测另停」 — and a budget that cannot be computed says nothing.

    Run as a subprocess on purpose: `append` is the round's write path, and
    turn-budget failing should not take it down. The cost is re-reading the
    transcript in that child, which is why the caller holds off until there
    are enough rounds for a verdict to be possible at all.
    """
    script = Path(__file__).resolve().parent / "turn-budget.py"
    try:
        proc = subprocess.run(
            [sys.executable, str(script)],
            capture_output=True, text=True, timeout=20, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 1:
        return ""
    spoken = [line for line in proc.stdout.splitlines() if line.strip()]
    return ("回合预算: " + "; ".join(spoken[:3])) if spoken else ""


def cmd_append(path: str) -> int:
    """Write a round YAML projection. Audit spans live in the DB; this file is
    an export. A write miss prints WARN and exits 0 so it cannot unwind a
    committed Apply (E5.4).
    """
    text = read_text(path)
    if not text.endswith("\n"):
        text += "\n"
    text, react_error = merge_react(text)
    if react_error:
        print("FAIL  " + react_error, file=sys.stderr)
        return 1
    text, audit_warn = merge_audit_export(text)
    if audit_warn:
        print("WARN  " + audit_warn, file=sys.stderr)
    folder = default_dir()
    text, round_warn = attach_round(text, folder)
    if round_warn:
        print("WARN  " + round_warn, file=sys.stderr)
    text = merge_facts(text)
    text = merge_opened(text, folder)
    merge_reads(folder, text)
    errors = validate(text, for_append=True)
    if errors:
        for e in errors:
            print("FAIL  " + e, file=sys.stderr)
        return 1
    dest = next_path(folder, dt.datetime.now())
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    except OSError as exc:
        print(
            "WARN  trace export write failed: %s (audit chain is source of truth)"
            % exc,
            file=sys.stderr,
        )
        print(render(text))
        return 0
    print("wrote %s" % dest)
    print(render(text))
    print(render_path(text, name=dest.name))
    # Stage-handoff observation (proposal 20261123): when this round's
    # stage differs from the previous trace's stage on the same feature,
    # say so — the person should start a fresh session for the new stage,
    # and the resume pack below is how the fresh one starts cheap.
    prev_stage = _previous_stage(field(text, "feature"), stage_of(text))
    if prev_stage and prev_stage != stage_of(text):
        print("STAGE_HANDOFF %s→%s 上一阶段已收口；新阶段在新会话里继续（record --new-session 消化）"
              % (prev_stage, stage_of(text)))
        # A stage flip is a fresh-window boundary even under the token
        # threshold, so the same assembly runs here as at CONTEXT_FULL.
        packed = checkpoint_line(field(text, "feature"), product_repo())
        if packed:
            print(packed)
    # Instrument observation (proposal 20261126): a round that delegated
    # ops.instrument should be visible in the trace the same way a stage
    # hop is — the bounded channel is only bounded while somebody can see
    # that it is open. Read the ledger the same command reads.
    _instrument_observation(text, product_repo())
    rounds, ctx = session_rounds()
    if rounds >= HANDOFF_ROUNDS:
        print(handoff_line(text, rounds, ctx))
        # B2: the line above promises "pick up from the ticket" — the bundle
        # is what makes that sentence true. Missing ticket/run/product is the
        # normal small-ticket case: resume stays a promise, append is fine.
        # A write failure only warns, the merge_facts rule (a helper that
        # could fail the round cannot run here).
        try:
            packed = resume_pack(text, rounds, ctx)
        except Exception:
            packed = None
        if packed is not None:
            print("RESUME %s — 新会话先读这份，按 open: 行接着跑" % packed)
        else:
            print("WARN  resume pack not written (no ticket/run for this feature)")
    if ctx >= CONTEXT_FULL:
        print(context_line(ctx, rounds))
        packed = checkpoint_line(field(text, "feature"), product_repo())
        if packed:
            print(packed)
    if rounds >= BUDGET_FROM_ROUND:
        budget = budget_line()
        if budget:
            print("WARN  " + budget, file=sys.stderr)
    return 0


def listed_traces(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(
        p
        for p in folder.glob("????????-???.yaml")
        if p.is_file() and re.match(r"^\d{8}-\d{3}\.yaml$", p.name)
    )


def cmd_list(limit: int) -> int:
    files = listed_traces(default_dir())
    if not files:
        print("no traces")
        return 0
    for path in files[-limit:]:
        text = path.read_text(encoding="utf-8")
        route = block(text, "route")
        ver = field(text, "schema_version") or "?"
        print(
            "%s\tv%s\t%s\t%s\t%s"
            % (
                path.name,
                ver,
                field(route, "module") or "-",
                field(text, "feature") or "-",
                field(text, "intent") or "-",
            )
        )
    return 0


def cmd_last() -> int:
    files = listed_traces(default_dir())
    if not files:
        print("no traces", file=sys.stderr)
        return 1
    path = files[-1]
    print(path)
    rc = cmd_render(str(path))
    if rc == 0:
        print(render_path(path.read_text(encoding="utf-8"), name=path.name))
    return rc


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("file")
    r = sub.add_parser("render")
    r.add_argument("file")
    a = sub.add_parser("append")
    a.add_argument("file", nargs="?", default="-")
    lst = sub.add_parser("list")
    lst.add_argument("-n", type=int, default=20)
    sub.add_parser("last")
    path_p = sub.add_parser("path", help="show actual runtime path for last or given trace")
    path_p.add_argument("file", nargs="?", default=None)
    paths_p = sub.add_parser("paths", help="table of runtime paths for last N traces")
    paths_p.add_argument("-n", type=int, default=20)
    stats_p = sub.add_parser("path-stats", help="frequency of route skeletons / first calls")
    stats_p.add_argument("-n", type=int, default=50)
    args = p.parse_args()
    if args.cmd == "check":
        return cmd_check(args.file)
    if args.cmd == "render":
        return cmd_render(args.file)
    if args.cmd == "append":
        return cmd_append(args.file)
    if args.cmd == "list":
        return cmd_list(args.n)
    if args.cmd == "last":
        return cmd_last()
    if args.cmd == "path":
        return cmd_path(args.file)
    if args.cmd == "paths":
        return cmd_paths(args.n)
    if args.cmd == "path-stats":
        return cmd_path_stats(args.n)
    return 2


if __name__ == "__main__":
    sys.exit(main())
