#!/usr/bin/env python3
"""session-cost.py reads a transcript the way the earlier hand-written
scripts did, without being written again each time.

Pins the three things a wrong reading would get quietly wrong: stream
chunks of one message count as one step, the wait on a tool result is not
model time, and a session left open overnight is not one slow step.

    python3 scripts/test_session_cost.py
"""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("session_cost", ROOT / "scripts" / "session-cost.py")
SC = importlib.util.module_from_spec(spec)
spec.loader.exec_module(SC)

T0 = datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc)


def at(seconds: float) -> str:
    return (T0 + timedelta(seconds=seconds)).isoformat()


def user(seconds: float, text: str = "继续") -> dict:
    return {"type": "user", "timestamp": at(seconds), "message": {"content": text}}


def result(seconds: float, call_id: str, body: str = "ok") -> dict:
    return {"type": "user", "timestamp": at(seconds),
            "message": {"content": [{"type": "tool_result", "tool_use_id": call_id, "content": body}]}}


def step(seconds: float, call_id: str, name: str = "Bash", out: int = 100, ctx: int = 50000, chunk: bool = False) -> dict:
    block = {"type": "tool_use", "id": call_id, "name": name, "input": {"command": "ls"}}
    message = {"id": "m-" + call_id, "usage": {"output_tokens": out, "input_tokens": ctx},
               "content": ([] if chunk else [block])}
    return {"type": "assistant", "timestamp": at(seconds), "message": message}


def write(lines: list[dict]) -> Path:
    path = Path(tempfile.mkdtemp(prefix="idev-session-cost-")) / "t.jsonl"
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    return path


class Reading(unittest.TestCase):
    def test_chunks_of_one_message_are_one_step(self):
        path = write([user(0), step(1, "a"), step(1.4, "a", chunk=True), result(3, "a")])
        found = SC.measure(path)
        self.assertEqual(found["steps"], 1)
        self.assertEqual(found["tools"], 1)

    def test_tool_wait_is_not_model_time(self):
        # 2s of thinking, then 8s of waiting on the command; 3s, then 1s.
        path = write([user(0), step(2, "a"), result(10, "a"), step(13, "b"), result(14, "b")])
        found = SC.measure(path)
        self.assertAlmostEqual(found["tool_wait_s"], 9.0)
        self.assertAlmostEqual(found["model_s"], 5.0)

    def test_a_overnight_gap_is_not_a_slow_step(self):
        path = write([user(0), step(1, "a"), result(3, "a"), step(90000, "b"), result(90001, "b")])
        found = SC.measure(path)
        self.assertEqual(found["steps"], 2)
        self.assertEqual(found["long_steps"], 0)

    def test_waiting_on_a_person_is_taken_out_of_model_time(self):
        call = {"type": "tool_use", "id": "q", "name": "AskUserQuestion", "input": {}}
        ask = {"type": "assistant", "timestamp": at(1), "message": {"id": "mq", "usage": {"output_tokens": 50}, "content": [call]}}
        answer = result(400, "q")
        path = write([user(0), ask, answer, step(403, "a"), result(404, "a")])
        found = SC.measure(path)
        self.assertAlmostEqual(found["human_wait_s"], 399.0)
        # 1s to ask and 3s after the answer; the 399s wait is not model time.
        self.assertAlmostEqual(found["model_s"], 4.0)

    def test_commands_are_labelled_from_their_input(self):
        self.assertEqual(SC.command_kind("Bash", {"command": "sleep 300; cat x"}), "shell:sleep")
        self.assertEqual(SC.command_kind("Bash", {"command": "git status"}), "shell:git")
        self.assertEqual(SC.command_kind("Bash", {"command": "ls", "run_in_background": True}), "shell:background")
        self.assertEqual(SC.command_kind("Agent", {"subagent_type": "idev-coder"}), "subagent")
        self.assertEqual(SC.command_kind("Read", {"file_path": "f"}), "read")

    def test_report_groups_steps_by_output_and_by_context(self):
        # Three steps: short output in a small context, short output in a
        # large one, and a long output. The context table holds only the
        # first two, so a long output cannot raise a context band.
        rows = [(1.0, 50, 50_000), (3.0, 50, 350_000), (60.0, 5000, 350_000)]
        found = {"latencies": rows}
        text = SC.report(dict(found, path="p", steps=3, turns=1, tools=0, tools_per_message=0.0,
                              single_tool_share=0.0, tool_wait_s=0.0, human_wait_s=0.0, model_s=64.0,
                              step_p50_s=3.0, step_p90_s=60.0, long_steps=1, long_steps_s=60.0,
                              big_output_steps=1, big_output_p50_s=60.0, ctx_p50=350_000, ctx_max=350_000,
                              output_tokens=5100, result_chars=0, by_label={}))
        self.assertIn("3000+      n=  1  p50  60.0s", text)
        self.assertIn("0-100      n=  1", text)
        self.assertIn("300+       n=  1  p50   3.0s", text)
        self.assertNotIn("200-300", text)

    def test_an_empty_transcript_is_zero_not_an_error(self):
        path = write([])
        found = SC.measure(path)
        self.assertEqual((found["steps"], found["model_s"], found["step_p50_s"]), (0, 0.0, 0.0))
        self.assertIn("steps=0", SC.report(found))


def main():
    unittest.main()


if __name__ == "__main__":
    main()
