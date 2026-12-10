#!/usr/bin/env python3
"""What the conductor did that the asking principle rules out, in one transcript.

    conductor-overreach.py            # this session's own transcript
    conductor-overreach.py <file>    # a named transcript
    conductor-overreach.py --json

Three shapes, all of them the conductor spending a person's turn or stepping
around them, and none of them visible in a trace:

    ask            the conductor's closing text offers the person a choice it
                   could have made: "要我把…落地吗", "需要提交或推送的话请告诉我",
                   "要不要重新开票" (whether to open a ticket, which ticket and
                   which scenario are idev's own mechanism)
    terminal       the conductor asked the person to run a line in the prompt
                   box, or typed `! <command>` for them
    gate-request  the conductor opened a terminal gate for a signoff
                   (`idev gate request`) instead of recording the words the
                   person had already said

It reports. Whether a given ask was one of the three real reasons to stop
(irreversible, no recommendation, information only the person has) is a
judgement this script does not make; a hit is for the conductor or a person to
read. Exit 0 whenever it ran, 2 when a named path is not a file.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import session_transcript  # noqa: E402

ASK = re.compile(
    r"要我把?[^\n。]{0,24}(吗|呢)|要不要(我|现在)?[^\n。]{0,16}(做|落地|删|提交)|需要(提交|推送)[^\n。]{0,12}请告诉我"
    r"|请告诉我[^\n。]{0,20}(哪|做|选|定)|等你(点名|决定|定案|选择|确认)|由你来?(做|改|定|操作)"
    r"|需要你(先)?(决定|定|拍板|确认)|先做哪(一)?项|你决定"
    r"|要不要(重新|另|新)?开(一张)?(新)?票|开不开票|用哪张票|绑哪张票|认哪张票"
    r"|(新票|小改|新需求|哪个场景|哪个配方|哪个阶段)[^\n。]{0,12}(由你|你定|你选|你决定|请你定)"
    # The ritual ask: whatever the person answers it is 确认 or 按推荐.
    r"|等你(确认|回复|回答)|请(你)?(确认|回复)|回复[\"“「『]?(确认|按推荐)|是否(继续|需要我)"
    r"|需要我(继续|接着|现在)|我可以(继续|接着|开始)[^\n。]{0,10}吗|(如果|若)(你)?(同意|确认|没问题)[^\n。]{0,12}(我|就)")
TERMINAL = re.compile(
    r"请在输入框里执行|开头的\s*`?!\s*`?\s*表示|在输入框里(执行|运行|输入)|`!` 前缀会让"
    r"|!\s*(?:IDEV_ROOT=\S+\s+)?\S*idev\s+(?:gate|lease|baseline|run)\b")
GATE_REQUEST = re.compile(r"\bidev\s+gate\s+request\b|\"gate\",\s*\"request\"")
IDEV_RUN = re.compile(r"idev\b.*\bgate\b|\bgate\s+request\b")


def _text_blocks(obj: dict) -> list[str]:
    content = (obj.get("message") or {}).get("content")
    if isinstance(content, str):
        return [content]
    out = []
    for block in content if isinstance(content, list) else []:
        if isinstance(block, dict) and block.get("type") == "text":
            out.append(str(block.get("text") or ""))
    return out


def _commands(obj: dict) -> list[str]:
    content = (obj.get("message") or {}).get("content")
    out = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        if block.get("name") not in ("Bash", "Shell", "shell"):
            continue
        out.append(str((block.get("input") or {}).get("command") or ""))
    return out


def measure(path: Path) -> dict:
    """The hits in one transcript, in order, with the turn they fell in.

    One assistant message is one step: it arrives as several stream chunks,
    so the message is read as a whole (by id) and a sentence counts once.
    """
    messages: dict[str, dict] = {}
    order: list[dict] = []
    turn = None
    turns: list[dict] = []

    def new_turn() -> None:
        nonlocal turn
        turn = {"n": len(turns) + 1, "ask": 0, "terminal": 0, "gate_request": 0, "asked": []}
        turns.append(turn)

    for obj in session_transcript.rows(path):
        kind = obj.get("type")
        stamp = session_transcript.when(obj)
        if kind == "user":
            content = (obj.get("message") or {}).get("content")
            real = isinstance(content, str) or (
                isinstance(content, list)
                and any(isinstance(b, dict) and b.get("type") == "text" for b in content)
                and not obj.get("isMeta"))
            if real:
                new_turn()
            order.append({"at": stamp, "kind": "user"})
            continue
        if kind != "assistant":
            continue
        message = obj.get("message") or {}
        entry = messages.get(message.get("id"))
        if entry is None:
            entry = {"texts": [], "commands": [], "seen": set()}
            messages[message.get("id")] = entry
            order.append({"at": stamp, "kind": "step", "entry": entry})
        for text in _text_blocks(obj):
            if text not in entry["texts"]:
                entry["texts"].append(text)
        for command in _commands(obj):
            if command not in entry["commands"]:
                entry["commands"].append(command)

    for item in order:
        if item["kind"] == "user" or turn is None:
            continue
        entry = item["entry"]
        text = "\n".join(entry["texts"])
        for hit in ASK.finditer(text):
            turn["ask"] += 1
            turn["asked"].append(text[max(0, hit.start() - 30): hit.end() + 20].replace("\n", " "))
        if TERMINAL.search(text):
            turn["terminal"] += 1
        if any(GATE_REQUEST.search(command) for command in entry["commands"]):
            turn["gate_request"] += 1

    turns_with = [t for t in turns if t["ask"] or t["terminal"] or t["gate_request"]]
    return {
        "path": str(path),
        "turns": len(turns),
        "asks": sum(t["ask"] for t in turns),
        "terminal": sum(t["terminal"] for t in turns),
        "gate_request": sum(t["gate_request"] for t in turns),
        "turns_with": turns_with,
    }


def _minutes(seconds: float) -> str:
    return "%.1f min" % (seconds / 60)


def report(found: dict) -> str:
    lines = [
        "# conductor-overreach %s" % found["path"],
        "turns=%d  offers a choice=%d  terminal lines=%d  gates opened=%d" % (
            found["turns"], found["asks"], found["terminal"], found["gate_request"]),
    ]
    for turn in found["turns_with"]:
        lines.append("turn %d: %s" % (
            turn["n"],
            " ".join(filter(None, [
                "asks x%d" % turn["ask"] if turn["ask"] else "",
                "terminal" if turn["terminal"] else "",
                "gate request" if turn["gate_request"] else ""]))))
        for asked in turn["asked"][:2]:
            lines.append("    " + asked)
    lines.append("a hit is for a person to read: an ask may be one of the three real reasons to stop")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("path", nargs="?", help="transcript jsonl; omitted means this session's own")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.path:
        path = Path(args.path)
        if not path.is_file():
            print(f"conductor-overreach: {path} is not a file", file=sys.stderr)
            return 2
    else:
        path = session_transcript.newest()
        if path is None:
            print("no transcript for this working directory")
            return 0
    found = measure(path)
    print(json.dumps(found, ensure_ascii=False, indent=1) if args.json else report(found))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except OSError as exc:
        print(f"conductor-overreach: {exc}", file=sys.stderr)
        sys.exit(2)
