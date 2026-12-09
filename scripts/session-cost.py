#!/usr/bin/env python3
"""Where a session's time went: model steps, tool waits, what filled the context.

    session-cost.py                  # this session's own transcript
    session-cost.py <file.jsonl>     # a named transcript
    session-cost.py --json [...]     # the same numbers as one JSON object

Reads the Claude Code transcript shape only. One assistant message is one
step (a message arrives as several stream chunks, so they are merged by
message id). A step's latency is its first chunk minus the user line
before it; a tool's wait is its result minus its call. Values outside
0..600s are dropped, so a session left open overnight does not count as
one slow step.

It measures and prints. What to change is not its call.

Exit 0 whenever a transcript was read, 2 when a named path is not a file.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import session_transcript  # noqa: E402

LIMIT = 600.0
LONG_STEP = 30.0
BIG_OUTPUT = 3000
HUMAN = frozenset({"ExitPlanMode", "AskUserQuestion"})
SHELLS = frozenset({"Shell", "Bash", "shell"})


def _blocks(obj: dict) -> list:
    content = (obj.get("message") or {}).get("content")
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _result_text(block: dict) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    return "".join(str(b.get("text") or "") for b in content if isinstance(b, dict)) if isinstance(content, list) else ""


def _command(raw: dict) -> str:
    return str(raw.get("command") or raw.get("cmd") or "")


def command_kind(name: str, raw: dict) -> str:
    """A coarse label for one tool call, from its name and input alone."""
    if name in ("Task", "Agent"):
        return "subagent"
    if name in SHELLS:
        cmd = _command(raw)
        if raw.get("run_in_background"):
            return "shell:background"
        if re.match(r"\s*sleep\s+\d", cmd):
            return "shell:sleep"
        if re.search(r"selfcheck\.sh|golden/record\.sh|agent-smoke\.sh|healthcheck\.sh|\bgo (build|vet|test)\b|\bmvn\b|\bnpm\b", cmd):
            return "shell:test/build"
        if re.search(r"scripts/(workflow|delegation|trace|check-feature|stage-gate|nudge|process-eval|turn-budget|session-cost)", cmd):
            return "shell:idev script"
        if re.search(r"\bgit\b", cmd):
            return "shell:git"
        if re.search(r"python3? -\s*<<|python3? /tmp", cmd):
            return "shell:inline script"
        if re.match(r"\s*(ls|cat|head|tail|grep|rg|sed|find|wc|stat|df|du)\b", cmd):
            return "shell:look"
        return "shell:other"
    if name in ("Read", "Grep", "Glob", "NotebookRead"):
        return "read"
    if name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return "write"
    if name.startswith("mcp__"):
        return "mcp"
    return name


def measure(path: Path) -> dict:
    """The numbers behind the report. Steps are merged by message id."""
    when = session_transcript.when
    messages: dict[str, dict] = {}
    order: list[dict] = []          # user lines and step starts, oldest first
    calls: dict[str, tuple] = {}
    results: list[tuple[str, float, int]] = []
    human_wait = 0.0
    turns = 0
    for obj in session_transcript.rows(path):
        kind = obj.get("type")
        stamp = when(obj)
        if kind not in ("user", "assistant") or stamp is None:
            continue
        blocks = _blocks(obj)
        if kind == "user":
            content = (obj.get("message") or {}).get("content")
            if isinstance(content, str) or any(b.get("type") == "text" for b in blocks):
                turns += 1
            for block in blocks:
                if block.get("type") != "tool_result":
                    continue
                call = calls.pop(block.get("tool_use_id"), None)
                if call is None:
                    continue
                started, label = call
                wait = max(0.0, (stamp - started).total_seconds())
                results.append((label, wait, len(_result_text(block))))
                if label in HUMAN:
                    human_wait += wait
            order.append({"at": stamp, "kind": "user"})
            continue
        message = obj.get("message") or {}
        usage = message.get("usage") or {}
        entry = messages.get(message.get("id"))
        if entry is None:
            entry = {"out": 0, "ctx": 0, "tools": 0}
            messages[message.get("id")] = entry
            order.append({"at": stamp, "kind": "step", "entry": entry})
        entry["out"] = max(entry["out"], int(usage.get("output_tokens") or 0))
        entry["ctx"] = max(entry["ctx"], sum(int(usage.get(key) or 0) for key in session_transcript.CTX_FIELDS))
        for block in blocks:
            if block.get("type") == "tool_use" and block.get("id") not in calls:
                entry["tools"] += 1
                raw = block.get("input") if isinstance(block.get("input"), dict) else {}
                calls[block["id"]] = (stamp, command_kind(str(block.get("name") or ""), raw))
    steps = [item["entry"] for item in order if item["kind"] == "step"]
    # A step's latency is its start minus the line before it: the tool
    # result it answers, or the person's message. The tool's own wait ended
    # at that result, so model time and tool wait do not overlap.
    latencies = []
    previous_at = None
    for item in order:
        if item["kind"] == "user":
            previous_at = item["at"]
            continue
        if previous_at is not None:
            gap = (item["at"] - previous_at).total_seconds()
            if 0 <= gap <= LIMIT:
                latencies.append((gap, item["entry"]["out"], item["entry"]["ctx"]))
        previous_at = item["at"]
    waits = [w for _, w, _ in results]
    by_label: dict[str, list] = {}
    for label, wait, size in results:
        slot = by_label.setdefault(label, [0, 0.0, 0])
        slot[0] += 1
        slot[1] += wait
        slot[2] += size
    with_tools = [s for s in steps if s["tools"]]
    return {
        "path": str(path),
        "steps": len(steps),
        "turns": turns,
        "tools": len(results),
        "tools_per_message": (sum(s["tools"] for s in with_tools) / len(with_tools)) if with_tools else 0.0,
        "single_tool_share": (sum(1 for s in with_tools if s["tools"] == 1) / len(with_tools)) if with_tools else 0.0,
        "tool_wait_s": sum(waits),
        "human_wait_s": human_wait,
        "model_s": sum(l[0] for l in latencies),
        "step_p50_s": _p([l[0] for l in latencies], 0.5),
        "step_p90_s": _p([l[0] for l in latencies], 0.9),
        "long_steps": sum(1 for l in latencies if l[0] > LONG_STEP),
        "long_steps_s": sum(l[0] for l in latencies if l[0] > LONG_STEP),
        "big_output_steps": sum(1 for l in latencies if l[1] >= BIG_OUTPUT),
        "big_output_p50_s": _p([l[0] for l in latencies if l[1] >= BIG_OUTPUT], 0.5),
        "ctx_p50": _p([s["ctx"] for s in steps if s["ctx"]], 0.5),
        "ctx_max": max((s["ctx"] for s in steps), default=0),
        "output_tokens": sum(s["out"] for s in steps),
        "result_chars": sum(r[2] for r in results),
        "by_label": {k: {"n": v[0], "wait_s": v[1], "chars": v[2]} for k, v in by_label.items()},
        # The step rows themselves, for grouping by something this script
        # did not anticipate. Latency, output tokens, context, tool count.
        "latencies": latencies,
    }


def _p(values, share: float) -> float:
    values = sorted(v for v in values if v is not None)
    return values[min(len(values) - 1, int(share * len(values)))] if values else 0.0


def _minutes(seconds: float) -> str:
    return "%.1f min" % (seconds / 60)


def _buckets(rows: list, edges: list, pick) -> list:
    """(label, latencies) for each band of `pick`; empty bands are left out.
    """
    out = []
    bands = list(zip(edges, edges[1:] + [None]))
    for lo, hi in bands:
        band = [r[0] for r in rows if pick(r) >= lo and (hi is None or pick(r) < hi)]
        if not band:
            continue
        if hi is None:
            label = "%d+" % lo
        else:
            label = "%d-%d" % (lo, hi)
        out.append((label, band))
    return out


def _bucket_lines(title: str, rows: list, edges: list, pick) -> list:
    lines = [title]
    for label, band in _buckets(rows, edges, pick):
        lines.append("  %-10s n=%3d  p50 %5.1fs  p90 %5.1fs  total %s" % (
            label, len(band), _p(band, 0.5), _p(band, 0.9), _minutes(sum(band))))
    return lines


def report(found: dict) -> str:
    rows = found["latencies"]
    lines = [
        "# session-cost %s" % found["path"],
        "steps=%d turns=%d tool_calls=%d" % (found["steps"], found["turns"], found["tools"]),
        "tools per message: %.2f  (single-tool messages: %.0f%%)" % (found["tools_per_message"], 100 * found["single_tool_share"]),
        "model time %s  (p50 %.1fs, p90 %.1fs per step)" % (_minutes(found["model_s"]), found["step_p50_s"], found["step_p90_s"]),
        "tool wait %s   waiting on a person %s" % (_minutes(found["tool_wait_s"]), _minutes(found["human_wait_s"])),
        "steps over %ds: %d, %s (%.0f%% of model time)" % (
            LONG_STEP, found["long_steps"], _minutes(found["long_steps_s"]),
            100 * found["long_steps_s"] / max(1e-9, found["model_s"])),
        "steps writing %d+ tokens: %d, p50 %.0fs" % (BIG_OUTPUT, found["big_output_steps"], found["big_output_p50_s"]),
        "context p50 %dk, max %dk; output %dk tokens; tool results %dk chars" % (
            found["ctx_p50"] / 1000, found["ctx_max"] / 1000, found["output_tokens"] / 1000, found["result_chars"] / 1000),
        "",
    ]
    # What a slow step is slow in. Output first: the same rows with output
    # held under 1k tokens are then grouped by context, so the two do not
    # mix. Tool count comes from a separate pass and is not bucketed here.
    lines += _bucket_lines("by output tokens:", rows, [0, 100, 300, 1000, 3000], lambda r: r[1])
    lines += _bucket_lines("by context in k tokens (output under 1k tokens):", [r for r in rows if r[1] < 1000],
                           [0, 100, 200, 300], lambda r: r[2] // 1000)
    lines.append("")
    lines.append("%-24s %6s %12s %12s" % ("tool", "calls", "wait", "result chars"))
    for label, row in sorted(found["by_label"].items(), key=lambda kv: -kv[1]["wait_s"]):
        lines.append("%-24s %6d %12.1fs %12dk" % (label, row["n"], row["wait_s"], row["chars"] / 1000))
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("path", nargs="?", help="transcript jsonl; omitted means this session's own")
    parser.add_argument("--json", action="store_true", help="print the numbers as one JSON object")
    args = parser.parse_args(argv)
    if args.path:
        path = Path(args.path)
        if not path.is_file():
            print(f"session-cost: {path} is not a file", file=sys.stderr)
            return 2
    else:
        path = session_transcript.newest()
        if path is None:
            print("no transcript for this working directory")
            return 0
    found = measure(path)
    if args.json:
        print(json.dumps(found, ensure_ascii=False, indent=1))
    else:
        print(report(found))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except OSError as exc:
        print(f"session-cost: {exc}", file=sys.stderr)
        sys.exit(2)
