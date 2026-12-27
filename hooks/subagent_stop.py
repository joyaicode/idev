#!/usr/bin/env python3
"""subagentStop / SubagentStop: append facts to IDEV_DATA/subagent-stops.jsonl.

Every row carries duration_ms and tool_call_count (0 when the host omitted
them) so timing coverage of the log is 100%. delegation.py copies into a
record the row of that record's own agent and workspace, found by id so no
row serves two records; CHANGED must be ⊆ modified_files.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib  # noqa: E402


def as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(x) for x in value if str(x).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _files_from_transcript(path_text: str) -> list:
    """Claude Code's SubagentStop payload carries no modified_files (0 of
    11411 rows had one, 2026-12-27), but it does carry the subagent's own
    transcript path. Walk that transcript's Write/Edit tool calls and
    collect the file paths — the same facts the missing field would have
    carried. Unparseable or missing transcript: [] (the fail-open at the
    reader stays in charge; this is best-effort, same as the hook)."""
    raw = str(path_text or "").strip()
    if not raw:
        return []
    try:
        text = Path(raw).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    files = []
    for line in text.splitlines():
        if '"name"' not in line or ("Write" not in line and "Edit" not in line):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        msg = obj.get("message") or {}
        content = msg.get("content") or []
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            if str(block.get("name")) not in ("Write", "Edit"):
                continue
            fp = str((block.get("input") or {}).get("file_path") or "")
            if fp and fp not in files:
                files.append(fp)
    return files


def _parse_time(value) -> dt.datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return dt.datetime.fromisoformat(text)
    except ValueError:
        return None


def _stamp_span(payload: dict) -> int:
    start = _parse_time(payload.get("started_at") or payload.get("startedAt"))
    end = _parse_time(payload.get("ended_at") or payload.get("endedAt"))
    if start is None or end is None or end < start:
        return 0
    return int((end - start).total_seconds() * 1000)


def _file_span(path: str) -> int:
    if not path:
        return 0
    try:
        st = Path(path).stat()
    except OSError:
        return 0
    birth = getattr(st, "st_birthtime", 0) or 0
    if birth <= 0 or st.st_mtime < birth:
        return 0
    return int((st.st_mtime - birth) * 1000)


def measured_duration(payload: dict) -> int:
    host = as_int(payload.get("duration_ms") or payload.get("durationMs"), 0)
    if host > 0:
        return host
    span = _stamp_span(payload)
    if span > 0:
        return span
    path = str(
        payload.get("agent_transcript_path")
        or payload.get("transcript_path")
        or payload.get("agentTranscriptPath")
        or ""
    )
    return _file_span(path)


def as_int(value, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", default="cursor", choices=("cursor", "claude"))
    args = parser.parse_args(argv)
    payload = lib.read_stdin()
    modified = as_list(
        payload.get("modified_files")
        or payload.get("modifiedFiles")
        or payload.get("files_modified")
    )
    if not modified:
        # Payload had no modified_files (Claude Code never sends one);
        # recover the same facts from the subagent's own transcript.
        modified = _files_from_transcript(
            str(payload.get("agent_transcript_path")
                or payload.get("transcript_path")
                or payload.get("agentTranscriptPath")
                or "")
        )
    row = {
        "id": uuid.uuid4().hex,
        "at": lib.now_iso(),
        "client": args.client,
        "status": str(payload.get("status") or ""),
        "subagent_type": str(payload.get("subagent_type") or payload.get("subagentType") or ""),
        "description": str(payload.get("description") or "")[:200],
        "duration_ms": measured_duration(payload),
        "tool_call_count": as_int(
            payload.get("tool_call_count") or payload.get("toolCallCount"), 0
        ),
        "message_count": as_int(payload.get("message_count") or payload.get("messageCount"), 0),
        "loop_count": as_int(payload.get("loop_count") or payload.get("loopCount"), 0),
        "workspace_roots": as_list(payload.get("workspace_roots") or payload.get("workspaceRoots")),
        "conversation_id": str(payload.get("conversation_id") or payload.get("session_id") or ""),
        "generation_id": str(payload.get("generation_id") or ""),
        "model": str(payload.get("model") or ""),
        "modified_files": modified,
        "transcript": str(
            payload.get("agent_transcript_path")
            or payload.get("transcript_path")
            or payload.get("agentTranscriptPath")
            or ""
        ),
        "task": str(payload.get("task") or "")[:500],
    }
    lib.append_jsonl(lib.data_dir() / "subagent-stops.jsonl", row)
    out = {"ok": True, "duration_ms": row["duration_ms"], "tool_call_count": row["tool_call_count"]}
    if not str(payload.get("summary") or "").strip():
        # The message is for the subagent, in its own next turn if the host
        # delivers one. It names the return as the report lines that go in
        # the last message, and the file first: a subagent that did the work
        # and then stopped without either is what happened on 2026-12-10.
        out["followup_message"] = (
            "idev: 产物先落盘,再把回报段作为最后一条消息交回"
            "(STATUS 到 CONCLUSION,只有这些行);只说「正在撰写」不算交回"
        )
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
