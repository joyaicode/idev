#!/usr/bin/env python3
"""codex-multi-agent-config: idempotent, preserving, and refusing to guess."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent


def load():
    spec = importlib.util.spec_from_file_location(
        "idev_codex_multi_agent_config", HERE / "codex-multi-agent-config.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CodexMultiAgentConfig(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = load()
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.path = self.home / "config.toml"
        self.env = mock.patch.dict(os.environ, {"CODEX_HOME": str(self.home)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.tmp.cleanup)

    def invoke(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.argv", ["codex-multi-agent-config.py", *args]):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = self.mod.main()
        return code, out.getvalue(), err.getvalue()

    def test_install_is_idempotent_and_unlink_restores_the_rest(self) -> None:
        original = 'model = "x"\n\n[demo]\nkeep = true\n'
        self.path.write_text(original, encoding="utf-8")

        code, out, err = self.invoke()
        self.assertEqual((code, err), (0, ""), out)
        first = self.path.read_text(encoding="utf-8")
        data = tomllib.loads(first)
        self.assertTrue(data["features"]["multi_agent_v2"]["enabled"])
        self.assertEqual(
            data["features"]["multi_agent_v2"]["max_concurrent_threads_per_session"], 9
        )

        code, out, err = self.invoke()
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), first)

        code, out, err = self.invoke("--unlink")
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)

    def test_check_reports_drift_without_writing(self) -> None:
        self.path.write_text('model = "x"\n', encoding="utf-8")
        before = self.path.read_text(encoding="utf-8")
        code, out, _ = self.invoke("--check")
        self.assertEqual(code, 1)
        self.assertIn("DRIFT", out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_existing_hand_written_v2_is_left_alone(self) -> None:
        original = 'model = "x"\n\n[features.multi_agent_v2]\nenabled = true\n'
        self.path.write_text(original, encoding="utf-8")
        code, out, err = self.invoke()
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)
        self.assertIn("already configured", out)

    def test_unbalanced_marker_is_refused(self) -> None:
        self.path.write_text(f"{self.mod.BEGIN}\nmodel = \"x\"\n", encoding="utf-8")
        code, _, err = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("REFUSED", err)

    def test_broken_toml_outside_the_block_is_refused(self) -> None:
        self.path.write_text("[oops\n", encoding="utf-8")
        code, _, err = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("invalid TOML", err)

    def test_custom_existing_v2_cap_survives(self) -> None:
        original = (
            'model = "x"\n\n[features.multi_agent_v2]\nenabled = true\n'
            "max_concurrent_threads_per_session = 3\n"
        )
        self.path.write_text(original, encoding="utf-8")
        code, out, err = self.invoke()
        self.assertEqual(code, 0, out)
        self.assertIn("default fanout wave is 4", err)
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)

    def test_disabled_existing_v2_is_refused_without_guessing(self) -> None:
        original = '[features.multi_agent_v2]\nenabled = false\n'
        self.path.write_text(original, encoding="utf-8")
        code, _, err = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("enabled = true", err)
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)

    def test_v2_enabled_overrides_agents_enabled_false(self) -> None:
        # Codex: features.multi_agent_v2.enabled takes precedence over
        # [agents].enabled = false. Treating this as broken would refuse a
        # config that can spawn.
        original = (
            '[features.multi_agent_v2]\nenabled = true\n'
            "max_concurrent_threads_per_session = 5\n\n"
            "[agents]\nenabled = false\n"
        )
        self.path.write_text(original, encoding="utf-8")
        code, out, err = self.invoke()
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)


class SmokeVerdict(unittest.TestCase):
    """The smoke verdict, decided without spending a model turn."""

    def setUp(self) -> None:
        self.mod = load()

    @staticmethod
    def answer(text: str) -> str:
        import json
        return json.dumps(
            {"type": "item.completed", "item": {"type": "agent_message", "text": text}},
            ensure_ascii=False,
        )

    def test_a_collab_answer_passes(self) -> None:
        for text in (
            "工具存在，当前活跃代理：\n- `/root`（running）",
            "list_agents 返回了当前代理列表",
            "`collaboration.list_agents` 调用成功",
            "TOOL=yes",
        ):
            code, message = self.mod.classify_smoke(self.answer(text))
            self.assertEqual(code, 0, text)
            self.assertIn("live", message)
        # A literal collab_tool_call event is proof too.
        code, message = self.mod.classify_smoke(
            '{"type":"item.completed","item":{"type":"collab_tool_call"}}'
        )
        self.assertEqual(code, 0)
        self.assertIn("live", message)

    def test_explicit_absence_fails(self) -> None:
        for text in ("TOOL=no", "该工具不存在", "当前会话没有向我暴露 collaboration"):
            code, message = self.mod.classify_smoke(self.answer(text))
            self.assertEqual(code, 1, text)
            self.assertIn("namespace", message)

    def test_unrecognizable_output_is_blocked_not_passed(self) -> None:
        code, _ = self.mod.classify_smoke("something else happened")
        self.assertEqual(code, 2)
        code, _ = self.mod.classify_smoke(self.answer("好的"))
        self.assertEqual(code, 2)


class CodexHostInstall(unittest.TestCase):
    """link-codex-agents.sh owns two things that must never drift apart:
    the five role files and the runtime that can spawn them."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.env = {**os.environ, "HOME": str(self.home)}
        for key in ("CODEX_HOME",):
            self.env.pop(key, None)
        self.config = self.home / ".codex" / "config.toml"
        self.agents = self.home / ".codex" / "agents"

    def run_link(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", str(HERE / "link-codex-agents.sh"), *args],
            capture_output=True, text=True, env=self.env,
        )

    def test_install_check_and_unlink_move_roles_and_runtime_together(self) -> None:
        done = self.run_link()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.agents / "idev-coder.toml").is_file())
        data = tomllib.loads(self.config.read_text(encoding="utf-8"))
        self.assertTrue(data["features"]["multi_agent_v2"]["enabled"])

        done = self.run_link("--check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

        done = self.run_link("--unlink")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(list(self.agents.glob("*.toml")) if self.agents.exists() else [], [])
        self.assertNotIn("multi_agent_v2", self.config.read_text(encoding="utf-8"))

    def test_check_reports_a_half_install(self) -> None:
        done = self.run_link()
        self.assertEqual(done.returncode, 0, done.stderr)
        # A host with the roles copied but the runtime off is exactly the
        # state that used to look installed and still could not spawn.
        done = subprocess.run(
            ["python3", str(HERE / "codex-multi-agent-config.py"), "--unlink"],
            capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        done = self.run_link("--check")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("multi-agent mode", done.stderr + done.stdout)


if __name__ == "__main__":
    unittest.main()
