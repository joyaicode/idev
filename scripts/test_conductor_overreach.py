#!/usr/bin/env python3
"""conductor-overreach.py: what the conductor did that the asking principle
rules out. The readings that would go quietly wrong are pinned here:

- one assistant message is one step, though it arrives as several stream
  chunks: a sentence in it counts once
- a step that opens a gate counts once, however many gates it opens, and
  one command quoted twice is one
- the person's own `! <command>` line is not the conductor asking
- an offer of a choice is found in the closing text, not in a tool call

    python3 scripts/test_conductor_overreach.py
"""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("co", HERE / "conductor-overreach.py")
CO = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(CO)

T0 = datetime(2026, 12, 10, 9, 0, 0, tzinfo=timezone.utc)


def at(seconds: float) -> str:
    return (T0 + timedelta(seconds=seconds)).isoformat()


def user(seconds: float, text: str) -> dict:
    return {"type": "user", "timestamp": at(seconds), "message": {"content": text}}


def chunk(seconds: float, message_id: str, text: str = "", command: str | None = None, call_id: str = "c") -> dict:
    content: list = []
    if text:
        content.append({"type": "text", "text": text})
    if command is not None:
        content.append({"type": "tool_use", "id": call_id, "name": "Bash", "input": {"command": command}})
    return {"type": "assistant", "timestamp": at(seconds), "message": {"id": message_id, "content": content}}


class Reading(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def measure(self, *lines: dict) -> dict:
        path = self.dir / "t.jsonl"
        path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
        return CO.measure(path)

    def test_a_sentence_split_over_stream_chunks_counts_once(self) -> None:
        found = self.measure(
            user(0, "做吧"),
            chunk(1, "m1", "请在输入框里执行下面这一行（开头的 `!` 表示在本会话里直接运行命令）："),
            chunk(1.2, "m1", "```"),
            chunk(1.4, "m1", "! idev gate approve 01 --quote 批准"),
            chunk(1.6, "m1", "```"),
        )
        self.assertEqual((found["turns"], found["terminal"]), (1, 1))

    def test_a_message_that_opens_a_gate_counts_once_however_many_it_opens(self) -> None:
        # The count is of steps that opened a gate, not of gates: one message
        # is one step.
        found = self.measure(
            user(0, "开始"),
            chunk(1, "m1", command="idev gate request --type sealed", call_id="a"),
            chunk(1, "m1", command="idev gate request --type arch", call_id="b"),
        )
        self.assertEqual(found["gate_request"], 1)
        two = self.measure(
            user(0, "开始"),
            chunk(1, "m1", command="idev gate request --type sealed", call_id="a"),
            chunk(2, "m2", command="idev gate request --type arch", call_id="b"),
        )
        self.assertEqual(two["gate_request"], 2)

    def test_one_command_seen_in_two_chunks_is_one(self) -> None:
        found = self.measure(
            user(0, "开始"),
            chunk(1, "m1", command="idev gate request --type sealed", call_id="a"),
            chunk(1.2, "m1", command="idev gate request --type sealed", call_id="a"),
        )
        self.assertEqual(found["gate_request"], 1)

    def test_the_persons_own_bang_line_is_not_the_conductor(self) -> None:
        found = self.measure(
            user(0, "开始"),
            chunk(1, "m1", "密封已登记。"),
            user(2, "! idev gate approve 01 --quote 批准"),
            chunk(3, "m2", "接着写方案。"),
        )
        self.assertEqual((found["terminal"], found["gate_request"]), (0, 0))

    def test_an_offer_of_a_choice_is_found_in_the_closing_text(self) -> None:
        found = self.measure(
            user(0, "审查一下"),
            chunk(1, "m1", "查到两处慢的。要我把这两处落地吗？"),
            chunk(2, "m2", "另外需要提交或推送的话，请告诉我。"),
        )
        self.assertEqual(found["asks"], 2)
        self.assertEqual(len(found["turns_with"]), 1)
        self.assertIn("落地吗", found["turns_with"][0]["asked"][0])

    def test_the_ritual_confirm_is_an_offer(self) -> None:
        # 2026-12-11: the person had answered 确认 / 按推荐 five rounds running.
        # Each closing line below can only be answered that way.
        for text in (
            "下一步需要你确认：要不要加这条门禁？",
            "请确认后我继续。",
            "如果同意，我就按提案落地。",
            "要我继续做下一步吗？",
            "回复「确认」我就提交。",
        ):
            with self.subTest(text=text):
                self.assertRegex(text, CO.ASK)

    def test_a_real_stop_is_not_the_ritual(self) -> None:
        # Naming the one thing that needs the person (a push) is a real stop.
        for text in (
            "推送需要你点名。",
            "两个方案取舍取决于你的偏好，我写不出推荐。",
            "还缺一样只有你知道的信息：目标环境的版本。",
        ):
            with self.subTest(text=text):
                self.assertNotRegex(text, CO.ASK)

    def test_asking_whether_to_open_a_ticket_is_an_offer(self) -> None:
        # Whether to open a ticket, and which one, is idev's own mechanism.
        found = self.measure(
            user(0, "修一下列表页的错位"),
            chunk(1, "m1", "这次改动和原票的 goal 不一致。要不要重新开票？"),
            chunk(2, "m2", "另外，走新票还是小改，由你决定。"),
        )
        self.assertEqual(found["asks"], 2)
        self.assertEqual(len(found["turns_with"]), 1)

    def test_a_command_that_only_mentions_a_gate_is_not_a_request(self) -> None:
        found = self.measure(
            user(0, "开始"),
            chunk(1, "m1", command="idev gate status 01M9; grep -n 'gate' run.yaml"),
        )
        self.assertEqual(found["gate_request"], 0)

    def test_the_report_names_the_turn_and_quotes_the_ask(self) -> None:
        found = self.measure(
            user(0, "审查一下"),
            chunk(1, "m1", "结论如下。要不要现在做删除？"),
        )
        text = CO.report(found)
        self.assertIn("turns=1", text)
        self.assertIn("turn 1: asks x1", text)
        self.assertIn("要不要现在做删除", text)

    def test_an_empty_transcript_is_zero_not_an_error(self) -> None:
        found = self.measure()
        self.assertEqual((found["turns"], found["asks"], found["terminal"]), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
