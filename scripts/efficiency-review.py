#!/usr/bin/env python3
"""What was slow and what was repeated, in the last N days. Facts, ranked.

    efficiency-review.py                 # last 1 day
    efficiency-review.py --days 7        # a week
    efficiency-review.py --json [...]    # the same rows as one JSON object
    efficiency-review.py --since <file>  # compare with a saved --json file

Reads what is already on disk and writes nothing but its report:

- session transcripts under ~/.claude/projects (the shape session-cost.py
    reads): tool time per command kind, foreground sleeps, steps over 30s,
    tools per message, tool results by size.
- delegation records in the product checkouts the install knows about:
    duration per kind, how many were sent back and done again, records whose
    checks failed.
- the conductor's own behaviour in the same transcripts (conductor-overreach):
    choices it offered that it could have made, lines it asked the person to
    run, gates it opened for a signoff.

It measures. What to change is not its call; `--since` only says whether a
number moved. Exit 0 whenever it ran, 2 when --since names a missing file.
"""
from __future__ import annotations

import argparse
import glob
import importlib.util
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import session_transcript  # noqa: E402

# session-cost.py has a dash in its name and cannot be imported; load it by path.
_spec = importlib.util.spec_from_file_location(
    "session_cost", Path(__file__).resolve().parent / "session-cost.py")
session_cost = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(session_cost)

_overreach = importlib.util.spec_from_file_location(
    "conductor_overreach", Path(__file__).resolve().parent / "conductor-overreach.py")
conductor_overreach = importlib.util.module_from_spec(_overreach)
_overreach.loader.exec_module(conductor_overreach)

TOP = 8


def _cutoff(days: int) -> datetime:
    return datetime.now().astimezone() - timedelta(days=days)


# What prior_failure says when an attempt numbered 2 or more was still sent
# back for something that failed a check: the conductor stamps the checks
# that did not pass. Anything else in that field is the writer describing a
# sibling shard, a new review round or a person stopping the last one.
_SENT_BACK = re.compile(r"检查未过|必须修掉")


def overreach(cutoff: datetime) -> dict:
    """What the conductor did that the asking principle rules out, in the window.

    Offers a choice, a line it asked the person to run, a gate it opened for a
    signoff. An offer may be one of the three real reasons to stop, so the
    number is for reading, not a verdict.
    """
    gates = terminal = asks = turns = 0
    worst: list[dict] = []
    for name in sorted(glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl"))):
        path = Path(name)
        try:
            if path.stat().st_mtime < cutoff.timestamp():
                continue
        except OSError:
            continue
        found = conductor_overreach.measure(path)
        if not found["turns"]:
            continue
        gates += found["gate_request"]
        terminal += found["terminal"]
        asks += found["asks"]
        turns += found["turns"]
        if found["gate_request"] or found["terminal"]:
            worst.append({"project": path.parent.name[-40:], "name": path.stem[:8],
                          "gates": found["gate_request"], "terminal": found["terminal"]})
    worst.sort(key=lambda row: -(row["gates"] * 3 + row["terminal"]))
    return {"asks": asks, "terminal": terminal, "gate_request": gates, "turns": turns,
            "sessions": worst[:TOP]}


def _stamp(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def sessions(cutoff: datetime) -> list[dict]:
    """One row per transcript modified after the cutoff, measured by session-cost."""
    rows = []
    for name in sorted(glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl"))):
        path = Path(name)
        try:
            if path.stat().st_mtime < cutoff.timestamp():
                continue
        except OSError:
            continue
        found = session_cost.measure(path)
        if not found["steps"]:
            continue
        found["project"] = path.parent.name
        found["name"] = path.stem[:8]
        rows.append(found)
    return rows


def slow(sessions_found: list[dict]) -> dict:
    """The slowest sessions, kinds and steps, and the sleeps run in the foreground."""
    kinds: dict[str, list] = defaultdict(lambda: [0, 0.0, 0])
    for found in sessions_found:
        for label, row in found["by_label"].items():
            slot = kinds[label]
            slot[0] += row["n"]
            slot[1] += row["wait_s"]
            slot[2] += row["chars"]
    by_kind = sorted(
        ({"kind": k, "n": v[0], "wait_s": v[1], "chars": v[2]} for k, v in kinds.items()),
        key=lambda r: -r["wait_s"])
    slowest = sorted(sessions_found, key=lambda f: -f["model_s"] - f["tool_wait_s"])[:TOP]
    tool_wait = sum(f["tool_wait_s"] for f in sessions_found)
    model = sum(f["model_s"] for f in sessions_found)
    sleeps = sum(f["by_label"].get("shell:sleep", {}).get("n", 0) for f in sessions_found)
    sleep_s = sum(f["by_label"].get("shell:sleep", {}).get("wait_s", 0.0) for f in sessions_found)
    return {
        "sessions": len(sessions_found),
        "steps": sum(f["steps"] for f in sessions_found),
        "model_s": model,
        "tool_wait_s": tool_wait,
        "by_kind": by_kind[:TOP],
        "slowest_sessions": [
            {"project": f["project"][-40:], "name": f["name"], "model_s": f["model_s"],
             "tool_wait_s": f["tool_wait_s"], "steps": f["steps"]}
            for f in slowest],
        "foreground_sleeps": sleeps,
        "foreground_sleep_s": sleep_s,
        "long_steps": sum(f["long_steps"] for f in sessions_found),
        "long_steps_s": sum(f["long_steps_s"] for f in sessions_found),
        "tools_per_message": (
            sum(f["tools_per_message"] * f["steps"] for f in sessions_found) / max(1, sum(f["steps"] for f in sessions_found))),
    }



# The test file a shell command runs: after an interpreter, or as a bare path.
_TEST_FILE = re.compile(
    r"(?:(?:node|pytest|python3?|bash|sh)\s+(?:-[a-zA-Z]+\s+)*)?"
    r"(?P<file>\$?[\w./$-]+\.spec\.[a-z]+)")

# Entry points that are not a test file.
_ENTRY = re.compile(
    r"\bworkflow\.py\s+(?:(?:--[\w-]+)(?:\s+(?!-[\w])[\w./-]+)?\s+)*(?P<sub>[a-z-]+)"
    r"|\bmvn\b|\bgo\s+test\b|\bego-browser\b"
    r"|\b(?:session-cost|efficiency-review|selfcheck|agents-check|process-eval|test-roster)\.(?:py|sh)\b")


def _test_files(text: str) -> list[str]:
    """The test files one shell command runs, each once."""
    # A path behind a shell variable ("$J/y.spec.cjs") is known only from its
    # last two segments; a plain path is kept as written.
    out = []
    for m in _TEST_FILE.finditer(text):
        name = m.group("file")
        out.append("/".join(name.split("/")[-2:]) if name.startswith("$") else name[-76:])
    return list(dict.fromkeys(out))


_VAR_TO_WORKFLOW = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(\S*/)?workflow\.py\b")


def _entries(text: str) -> list[str]:
    """The entry points one shell command runs, each once.

    Most commands reach workflow.py through a variable set at the start of
    the same command ("W=.../workflow.py; python3 $W next"), so a variable
    that was set to it stands in for the name.
    """
    for m in _VAR_TO_WORKFLOW.finditer(text):
        text = text.replace("$" + m.group(1) + " ", "workflow.py ")
        text = text.replace("${" + m.group(1) + "} ", "workflow.py ")
    out = []
    for m in _ENTRY.finditer(text):
        out.append(m.group("sub") and "workflow.py " + m.group("sub") or m.group(0))
    return list(dict.fromkeys(out))


def repeated(cutoff: datetime) -> dict:
    """What was run again and again in the window.

    The target is counted, not the command text: real commands differ in the
    `cd` and the variables in front. A test run many times is a candidate for
    a narrower loop, not a verdict — a test is meant to run again after a
    change. What matters is the same file far more often than its neighbours.
    """
    import session_transcript

    tests: Counter = Counter()
    entries: Counter = Counter()
    for name in sorted(glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl"))):
        path = Path(name)
        try:
            if path.stat().st_mtime < cutoff.timestamp():
                continue
        except OSError:
            continue
        for tool, raw in session_transcript.tool_uses(path, since=cutoff):
            if tool not in ("Bash", "Shell", "shell"):
                continue
            text = str(raw.get("command") or "")
            for hit in _test_files(text):
                tests[hit] += 1
            for hit in _entries(text):
                entries[hit] += 1
    return {
        "commands": entries.most_common(TOP),
        "tests": tests.most_common(TOP),
        "test_runs": sum(tests.values()),
        "test_files": len(tests),
    }


def delegations(repos: list[Path], cutoff: datetime) -> dict:
    """Per kind: count, median and longest duration, sent back and done again, failed checks."""
    try:
        import record_paths
        import safeyaml
    except ImportError:  # pragma: no cover
        return {"kinds": [], "note": "lib not importable"}
    rows: dict[str, list] = defaultdict(list)
    failures: Counter = Counter()
    failed: Counter = Counter()
    total = 0
    for repo in repos:
        loaded = []
        for pattern in record_paths.REPO_GLOBS:
            for path in sorted(repo.glob(pattern)):
                record = safeyaml.mapping(path)
                if record is not None:
                    loaded.append((path, record))
        pairs = record_paths.distinct(loaded)
        kinds = record_paths.attempt_kinds(pairs)
        for path, record in pairs:
            started, finished = _stamp(record.get("started_at")), _stamp(record.get("finished_at"))
            if not (started and finished):
                continue
            if started < cutoff:
                continue
            kind = str(record.get("kind"))
            rows[kind].append((finished - started).total_seconds())
            total += 1
            if any(str(v).startswith("FAIL") for v in (record.get("checks") or {}).values()):
                failed[kind] += 1
            # An attempt numbered 2 or more that was sent back for a check
            # that did not pass, and so done again. A sibling shard or a new
            # round is also numbered 2 or more, and is not work repeated.
            if kinds[path] == "retry" and _SENT_BACK.search(
                    str((record.get("brief") or {}).get("prior_failure") or "")):
                failures[kind] += 1
    out = []
    for kind, durations in rows.items():
        durations.sort()
        out.append({"kind": kind, "n": len(durations), "p50_s": durations[len(durations) // 2],
                    "max_s": durations[-1], "total_s": sum(durations),
                    "retries": failures[kind], "failed_checks": failed[kind]})
    out.sort(key=lambda r: -r["total_s"])
    return {"records": total, "kinds": out[:TOP], "retries": sum(failures.values()),
            "failed_checks": sum(failed.values())}


# A real retrieval: the command's own program is knowledge.py, not a grep or
# a heredoc that mentions it. `search` is a round; `read` is reading a hit.
# A call is `python3 <path>/knowledge.py search|read`. Only the interpreter
# form counts: a bare `knowledge.py …` after an echo, a grep pattern, or
# inside a heredoc body is a mention. `cd X; …` and `&&` chaining are the
# normal shapes, so the program may follow `;`, `&&`, `||`, `|` or the start.
_RETRIEVAL = re.compile(
    r"(?:\A|[;&|]\s*|\s)python[\d.]*\s+(?:\S*[/\s])?\S*knowledge\.py\s+(search|read)\b")
_REPO = re.compile(r"--repo\s+(\S+)")
# The last `cd X;` before the call, wherever it sits in the command.
# `cd X` at the start of the command or after a separator; the `cd` must
# stand as its own word (a `cd` inside a quoted string does not count).
_LAST_CD = re.compile(r"(?:\A|[;&|(])\s*cd\s+([^\s;&|)]+)")
# `NAME=/some/path` assignments earlier in the same command.
_ASSIGN = re.compile(r"(?:\A|[;&|]\s*)([A-Za-z_][A-Za-z0-9_]*)=('|\"|)(/[^\s'\";&|]+)\2(?=[\s;&|]|\Z)")


def _tool_commands(path: Path) -> list[str]:
    """Every Bash command in one transcript, in order. A failed read yields nothing.

    This host does not record each call's working directory (the input holds
    ``command`` and ``description`` only), so where ``--repo .`` or
    ``--repo $REPO`` points is read from the command text itself.
    """
    out: list[str] = []
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"tool_use"' not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                content = (row.get("message") or {}).get("content")
                if not isinstance(content, list):
                    continue
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_use" \
                            and block.get("name") == "Bash":
                        command = str((block.get("input") or {}).get("command") or "")
                        if command:
                            out.append(_without_heredocs(command))
    except OSError:
        pass
    return out


_HEREDOC_OPENER = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1[^\n]*\n")


def _without_heredocs(command: str) -> str:
    """The command with heredoc bodies removed.

    A script pasted after `python3 - <<'PY'` often quotes a command as a
    sample or writes it into a file; none of that ran as a shell command.
    Everything from the line after the opener to the closing line is
    dropped. A body that is never closed runs to the end. The scan resumes
    right after the opener, on the text that follows the removed body, so
    it always moves forward and always ends.
    """
    at = 0
    while True:
        m = _HEREDOC_OPENER.search(command, at)
        if not m:
            return command
        close = re.search(r"(?m)^[ \t]*" + re.escape(m.group(2)) + r"[ \t]*(?:\n|$)", command[m.end():])
        end = m.end() + close.end() if close else len(command)
        command = command[:m.end()] + command[end:]
        at = m.end()


def _repo_label(command: str, hit: "re.Match[str]") -> str:
    """Which repo one retrieval was run against, from the command text.

    The host does not record a working directory per call, so `--repo .`
    and `--repo $VAR` are resolved from what the command itself says: the
    last `cd X;` (followed by a separator, so a `cd` inside a string does
    not count) and `VAR=/path` assignments made earlier in the command.
    Whatever is set outside this command cannot be seen, so that stays "-".
    """
    before = command[:hit.start()]
    repo = _REPO.search(command, hit.end())
    given = (repo.group(1) if repo else "").strip("\"'")
    if given and given not in (".", "./") and not given.startswith("$"):
        return Path(given.rstrip("/")).name
    if given.startswith("$"):
        name = given.lstrip("$")
        found = None
        for m in _ASSIGN.finditer(before):
            if m.group(1) == name:
                found = m.group(3)
        if found:
            return Path(found.rstrip("/")).name
    cd = None
    for m in _LAST_CD.finditer(before):
        cd = m.group(1).rstrip("/&")
    return Path(cd).name if cd else "-"



def retrieval(cutoff: datetime) -> dict:
    """How often the distilled knowledge was retrieved, per repo, in the window.

    Counted from tool calls, not from pages or reports: a report can say
    "3 rounds" and the transcript is what says whether it happened. One
    command that chains three searches counts three. A search against a repo
    that is not whitelisted answers "no whitelist" and cannot be read off
    the command, so the returns are counted too.
    """
    rounds: Counter = Counter()
    reads: Counter = Counter()
    for name in sorted(glob.glob(os.path.expanduser("~/.claude/projects/*/**/*.jsonl"), recursive=True)):
        path = Path(name)
        try:
            if path.stat().st_mtime < cutoff.timestamp():
                continue
        except OSError:
            continue
        for command in _tool_commands(path):
            for hit in _RETRIEVAL.finditer(command):
                label = _repo_label(command, hit)
                if hit.group(1) == "search":
                    rounds[label] += 1
                else:
                    reads[label] += 1
    out = [{"repo": r, "rounds": rounds[r], "reads": reads[r]} for r in sorted(set(rounds) | set(reads))]
    out.sort(key=lambda row: -row["rounds"])
    return {"searches": sum(rounds.values()), "reads": sum(reads.values()), "by_repo": out[:TOP]}


def product_repos() -> list[Path]:
    import json

    repos = []
    config = Path(__file__).resolve().parents[1] / "state" / "outbound-config.json"
    try:
        root = json.loads(config.read_text(encoding="utf-8")).get("product_root")
        if root:
            repos.append(Path(root))
    except (OSError, ValueError):
        pass
    for path in glob.glob(os.path.expanduser("~/go/src/coding.jd.com/*/")):
        if (Path(path) / ".idev" / "marker.yaml").is_file():
            repos.append(Path(path))
    return sorted(set(repos))


def _minutes(seconds: float) -> str:
    return "%.1f min" % (seconds / 60)


def report(found: dict) -> str:
    s, r = found["slow"], found["repeated"]
    lines = [
        "# efficiency-review  %s  (last %s day(s))" % (found["at"][:16], found["days"]),
        "sessions=%d steps=%d  model %s  tool wait %s" % (
            s["sessions"], s["steps"], _minutes(s["model_s"]), _minutes(s["tool_wait_s"])),
        "tools per message %.2f  foreground sleeps %d (%s)  steps over 30s %d (%s)" % (
            s["tools_per_message"], s["foreground_sleeps"], _minutes(s["foreground_sleep_s"]),
            s["long_steps"], _minutes(s["long_steps_s"])),
        "",
        "## slow",
        "%-26s %7s %12s" % ("command kind", "calls", "wait"),
    ]
    for row in s["by_kind"]:
        lines.append("%-26s %7d %12s" % (row["kind"], row["n"], _minutes(row["wait_s"])))
    lines += ["", "%-44s %8s %5s" % ("slowest session", "model+tool", "steps")]
    for row in s["slowest_sessions"]:
        lines.append("%-44s %8s %5d" % (
            row["project"] + "/" + row["name"], _minutes(row["model_s"] + row["tool_wait_s"]), row["steps"]))
    d = found["delegations"]
    c = found["conductor"]
    lines += ["", "## conductor",
             "turns=%d  offered a choice=%d  asked the person to run a line=%d  opened a gate for a signoff=%d" % (
                 c["turns"], c["asks"], c["terminal"], c["gate_request"]),
             "an offer may be one of the three real reasons to stop (irreversible, no recommendation, "
             "information only the person has); a line to run or a gate opened for a signoff is not"]
    for row in c["sessions"]:
        lines.append("%-44s gates=%d terminal=%d" % (row["project"] + "/" + row["name"], row["gates"], row["terminal"]))
    lines += ["", "## delegated (records started in the window)",
             "records=%d sent-back-and-done-again=%d failed_checks=%d" % (
        d["records"], d["retries"], d["failed_checks"]),
        "%-26s %5s %9s %9s %7s %6s" % ("kind", "n", "p50", "max", "total", "again")]
    for row in d["kinds"]:
        lines.append("%-26s %5d %8.0fs %8.0fs %6.0fm %6d" % (
            row["kind"], row["n"], row["p50_s"], row["max_s"], row["total_s"] / 60, row["retries"]))
    listed = sum(row["n"] for row in d["kinds"])
    if listed < d["records"]:
        lines.append("... %d records of other kinds not listed" % (d["records"] - listed))
    k = found["retrieval"]
    lines += ["", "## knowledge retrieval (knowledge.py in Bash calls, main sessions and sub-agents)",
             "searches=%d reads=%d" % (k["searches"], k["reads"])]
    for row in k["by_repo"]:
        lines.append("%-44s searches=%4d reads=%3d" % (row["repo"], row["rounds"], row["reads"]))
    lines += ["", "## repeated",
             "test runs %d over %d test files" % (r["test_runs"], r["test_files"]),
             "%-76s %5s" % ("the same test file, run most often", "times")]
    for text, n in r["tests"]:
        lines.append("%-76s %5d" % (text[-76:], n))
    lines += ["", "%-76s %5s" % ("entry point or command, run most often", "times")]
    for text, n in r["commands"]:
        lines.append("%-76s %5d" % (text[:76], n))
    lines += ["", "## since last time"]
    for line in found["since"]:
        lines.append(line)
    return "\n".join(lines)


def compare(now: dict, before: dict) -> list[str]:
    """Whether the numbers moved. Says nothing about why."""
    out = []
    pairs = [
        ("model time", "model_s", "min"), ("tool wait", "tool_wait_s", "min"),
        ("foreground sleep", "foreground_sleep_s", "min"),
        ("time in steps over 30s", "long_steps_s", "min"),
    ]
    for label, key, unit in pairs:
        a, b = before["slow"].get(key), now["slow"].get(key)
        if a is None or b is None:
            continue
        out.append("%-24s %8.1f -> %8.1f %s" % (label, a / 60, b / 60, unit))
    a, b = before["slow"].get("tools_per_message"), now["slow"].get("tools_per_message")
    if a is not None and b is not None:
        out.append("%-24s %8.2f -> %8.2f" % ("tools per message", a, b))
    a, b = before["delegations"].get("retries"), now["delegations"].get("retries")
    if a is not None and b is not None:
        out.append("%-24s %8d -> %8d" % ("delegations done again", a, b))
    a, b = before.get("retrieval", {}).get("searches"), now.get("retrieval", {}).get("searches")
    if a is not None and b is not None:
        out.append("%-24s %8d -> %8d" % ("knowledge searches", a, b))
    out.append("raw totals move with how much work was done; read them beside sessions and records")
    return out


# The records whose executors owe a KNOWLEDGE: line (delegation.py
# knowledge-declared). A window with these and no retrieval is the shape the
# retrieval floor exists for.
REVIEW_KINDS = ("review.report", "deliver.advance", "verify.plan", "verify.run", "ops.classify")


def signals(now: dict, before: dict | None = None) -> list[str]:
    """What in this turn's numbers is worth a person's attention.

    The thresholds name the shapes this loop exists for: sleeping in the
    foreground, long single steps, one test file run far more often than the
    rest, a review that retrieved nothing. They are not a score and block nothing.
    """
    s, r = now["slow"], now["repeated"]
    hits: list[str] = []
    if s["foreground_sleep_s"] >= 60:
        hits.append("foreground-sleep: %.0f min of sleeping in the foreground" % (s["foreground_sleep_s"] / 60))
    if s["long_steps"] and s["long_steps_s"] / max(1, s["model_s"]) >= 0.30:
        hits.append("long-steps: %d steps over 30s take %.0f%% of model time" % (
            s["long_steps"], 100 * s["long_steps_s"] / max(1, s["model_s"])))
    if r["test_runs"] and r["tests"]:
        top_file, top_n = r["tests"][0]
        median = sorted(n for _, n in r["tests"])[len(r["tests"]) // 2]
        if top_n >= 8 and top_n >= 4 * max(1, median):
            hits.append("repeated-test: %s ran %d times; the median test file ran %d" % (top_file, top_n, median))
    conductor = now["conductor"]
    if conductor["gate_request"] or conductor["terminal"]:
        hits.append("conductor: opened %d gate(s) for a signoff and asked for %d line(s) to be run; "
                    "a signoff is the person's words in the conversation, or machine checks" % (
                        conductor["gate_request"], conductor["terminal"]))
    if conductor["turns"] and conductor["asks"] >= 6 * conductor["turns"]:
        hits.append("conductor: offered a choice %d times in %d turns; each offer costs the person a turn" % (
            conductor["asks"], conductor["turns"]))
    k = now.get("retrieval") or {}
    reviewed = sum(row["n"] for row in now["delegations"]["kinds"] if row["kind"] in REVIEW_KINDS)
    if reviewed and not k.get("searches"):
        hits.append("no-retrieval: %d review and stage records, and no knowledge search at all" % reviewed)
    if reviewed >= 3 and k.get("searches", 0) < 3 * reviewed:
        hits.append("few-retrieval: %d knowledge searches beside %d review and stage records; "
                    "each lens owes at least 3 rounds before it concludes" % (k.get("searches", 0), reviewed))
    for row in now["delegations"]["kinds"]:
        if row["n"] >= 4 and row["retries"] * 4 >= row["n"]:
            hits.append("done-over: %s was sent back and done again %d of %d" % (
                row["kind"], row["retries"], row["n"]))
            break
    if before is not None:
        b = before["slow"]
        was, is_ = b.get("foreground_sleep_s", 0), s["foreground_sleep_s"]
        if was >= 60 and is_ < was / 2:
            hits.append("improved: foreground sleep %.0f -> %.0f min" % (was / 60, is_ / 60))
        elif was < 60 and is_ >= 120:
            hits.append("regressed: foreground sleep %.0f -> %.0f min" % (was / 60, is_ / 60))
    return hits


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=int, default=1)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--since", help="a file written by an earlier --json run")
    args = parser.parse_args(argv)
    cutoff = _cutoff(args.days)
    repos = product_repos()
    found = {
        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "days": args.days,
        "slow": slow(sessions(cutoff)),
        "repeated": repeated(cutoff),
        "delegations": delegations(repos, cutoff),
        "conductor": overreach(cutoff),
        "retrieval": retrieval(cutoff),
        "since": [],
    }
    if args.since:
        path = Path(args.since)
        if not path.is_file():
            print(f"efficiency-review: {path} is not a file", file=sys.stderr)
            return 2
        try:
            found["since"] = compare(found, json.loads(path.read_text(encoding="utf-8")))
        except (ValueError, KeyError, TypeError) as exc:
            found["since"] = ["could not compare with %s: %s" % (path, exc)]
    print(json.dumps(found, ensure_ascii=False, indent=1) if args.json else report(found))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except OSError as exc:
        print(f"efficiency-review: {exc}", file=sys.stderr)
        sys.exit(2)
