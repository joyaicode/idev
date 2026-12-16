#!/usr/bin/env python3
"""Turn on Codex's multi-subagent mode for idev, idempotently.

    python3 scripts/codex-multi-agent-config.py            # write ~/.codex/config.toml
    python3 scripts/codex-multi-agent-config.py --check    # report only
    python3 scripts/codex-multi-agent-config.py --unlink   # remove only idev's block

Codex exposes `spawn_agent` only when the selected multi-agent version is not
`Disabled`. The V1 fallback is on by default, but V2 (the path with task names,
role definitions and the configured concurrency slots) is stable-but-off. A
fresh install therefore has the five idev roles on disk and still cannot fan
out reliably. This script makes the host side explicit:

    [features.multi_agent_v2]
    enabled = true
    max_concurrent_threads_per_session = 9
    tool_namespace = "collaboration"

`max_concurrent_threads_per_session` counts the root too. 9 total / 8 children
matches idev's fanout cap (4 default, 8 max). V2 ignores `agents.max_depth`, so
the V1 fallback stays at its default depth; idev executors do not spawn.

Only the block between the two markers is owned by this script. Everything
else in config.toml is copied byte-for-byte. A malformed or duplicated marker
block is refused rather than guessed at: overwriting someone's hand-edited
config is worse than stopping.

The file is written atomically and through a symlink to its real target, so a
dotfiles-managed config keeps being the same file.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

BEGIN = "# >>> idev codex multi-agent >>>"
END = "# <<< idev codex multi-agent <<<"
CHILD_SLOTS = 8
CONFIG_BLOCK = f"""{BEGIN}
# Managed by idev scripts/codex-multi-agent-config.py. Do not edit inside this block.
[features.multi_agent_v2]
enabled = true
max_concurrent_threads_per_session = {CHILD_SLOTS + 1}
tool_namespace = "collaboration"
{END}
"""


class Refused(Exception):
    """A config state this script will not rewrite."""


def codex_home() -> Path:
    override = os.environ.get("CODEX_HOME", "").strip()
    return Path(override).expanduser() if override else Path.home() / ".codex"


def config_path() -> Path:
    return codex_home() / "config.toml"


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def parse(text: str, path: Path) -> dict:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise Refused(f"{path}: invalid TOML ({exc})") from None


def marker_span(lines: list[str], path: Path) -> tuple[int, int] | None:
    begins = [i for i, line in enumerate(lines) if line.strip() == BEGIN]
    ends = [i for i, line in enumerate(lines) if line.strip() == END]
    if not begins and not ends:
        return None
    if len(begins) != 1 or len(ends) != 1:
        raise Refused(
            f"{path}: found {len(begins)} begin and {len(ends)} end markers; "
            "remove the extra blocks by hand and re-run"
        )
    if ends[0] < begins[0]:
        raise Refused(f"{path}: the idev end marker comes before its begin marker")
    return begins[0], ends[0]


def strip_block(text: str, path: Path) -> str:
    """The config without idev's block, trailing whitespace normalised."""
    lines = text.splitlines()
    span = marker_span(lines, path)
    if span is None:
        return text
    start, end = span
    kept = lines[:start] + lines[end + 1:]
    return "\n".join(kept).strip() + "\n" if kept else ""


def render(base: str) -> str:
    body = base.strip()
    return (body + "\n\n" if body else "") + CONFIG_BLOCK


def inspect(text: str, path: Path) -> list[str]:
    """Problems that make the effective config unable to fan out."""
    data = parse(text, path)
    problems: list[str] = []
    v2 = (data.get("features") or {}).get("multi_agent_v2")
    if isinstance(v2, bool):
        v2 = {"enabled": v2}
    if not isinstance(v2, dict) or v2.get("enabled") is not True:
        problems.append("features.multi_agent_v2.enabled is not true")
    agents = data.get("agents") or {}
    if not isinstance(agents, dict):
        problems.append("agents is not a table")
        return problems
    # Codex: an enabled features.multi_agent_v2 takes precedence over
    # [agents].enabled=false, so only the V1 fallback is actually disabled.
    if agents.get("enabled") is False and not (isinstance(v2, dict) and v2.get("enabled") is True):
        problems.append("agents.enabled is false")
    v2_slots = v2.get("max_concurrent_threads_per_session") if isinstance(v2, dict) else None
    child_slots = agents.get("max_concurrent_threads_per_session")
    explicit_slots = isinstance(v2_slots, int) or isinstance(child_slots, int)
    effective = v2_slots if isinstance(v2_slots, int) else 4
    if not isinstance(v2_slots, int) and isinstance(child_slots, int):
        effective = child_slots + 1
    if effective < 2:
        problems.append(
            f"multi-agent concurrency is {effective}; slot 1 is the root, so no child can spawn"
        )
    elif explicit_slots and effective - 1 < 4:
        # fanout.py's default wave is 4 shards, max 8. A lower cap still works
        # (the rest queue), but it should be visible before someone wonders
        # why the 4-way review wave runs two at a time.
        print(
            f"NOTE concurrency allows {effective - 1} child slots; "
            "idev's default fanout wave is 4 and its cap is 8",
            file=sys.stderr,
        )
    return problems


def write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    target = path.resolve() if path.exists() else path
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise


def classify_smoke(events: str) -> tuple[int, str]:
    """Decide whether a real Codex turn reached the collaboration tools.

    Kept pure so the verdict is testable without a model call. `codex exec
    --json` does not reliably emit a collab_tool_call item for list_agents, so
    the final agent_message is authoritative: a model that ran the tool answers
    with agent/代理 content, and only an explicit no/TOOL=no means it was
    missing. No answer at all stays BLOCKED rather than a silent pass.
    """
    import json as _json

    answers: list[str] = []
    for line in events.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = _json.loads(line)
        except ValueError:
            continue
        item = data.get("item") or {}
        if data.get("type") == "item.completed" and item.get("type") == "agent_message":
            answers.append(str(item.get("text") or ""))
    text = "\n".join(answers)
    if '"type":"collab_tool_call"' in events or '"type": "collab_tool_call"' in events:
        return 0, "PASS collaboration tools are live (a collab_tool_call was emitted)"
    if "TOOL=no" in text or "工具不存在" in text or "没有向我暴露" in text:
        return 1, (
            "FAIL collaboration tools did not reach the model. The provider must "
            "forward Responses API `type: namespace` tool declarations; a gateway "
            "that only forwards plain function tools will drop spawn_agent/list_agents."
        )
    if answers and (
        "代理" in text or "工具存在" in text or "TOOL=yes" in text or "调用成功" in text
    ) or '"type":"collab_tool_call"' in events:

        return 0, "PASS collaboration tools are live (the agent used a collaboration tool)"
    return 2, "BLOCKED smoke produced no recognizable agent answer"

def smoke(timeout_s: int) -> int:
    """Ask Codex to call a collaboration tool and report what it saw.

    A config check cannot tell whether the model's provider forwards namespace
    tools such as `collaboration.spawn_agent`. This starts a paid model turn,
    so it only runs when a person asks for `--smoke`, never during install.
    """
    codex = shutil.which("codex")
    if not codex:
        print("SKIP codex CLI not on PATH; cannot smoke the tool surface")
        return 0
    prompt = (
        "直接调用 collaboration.list_agents（不要参数，不要 exec_command）。"
        "如果该工具不存在，只回答 TOOL=no。"
    )
    try:
        done = subprocess.run(
            [codex, "exec", "--skip-git-repo-check", "--ephemeral",
             "--config", 'approval_policy="never"', "--json", prompt],
            capture_output=True, text=True, timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        print(f"FAIL smoke timed out after {timeout_s}s", file=sys.stderr)
        return 1
    events = done.stdout + done.stderr
    code, message = classify_smoke(events)
    if code == 2:
        # Keep the raw JSONL next to the verdict so BLOCKED names its cause
        # instead of making the next person reproduce the same turn.
        try:
            path = Path(tempfile.gettempdir()) / "idev-codex-smoke-last.jsonl"
            path.write_text(events, encoding="utf-8")
            message += f" (raw events: {path})"
        except OSError:
            pass
    print(message, file=sys.stdout if code == 0 else sys.stderr)
    return code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="verify only; change nothing")
    parser.add_argument("--unlink", action="store_true", help="remove idev's block only")
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="run one real codex turn and verify collaboration tools reach the model",
    )
    args = parser.parse_args()

    if args.smoke:
        return smoke(timeout_s=180)

    path = config_path()
    original = read(path)
    try:
        base = strip_block(original, path)
        # Validate what remains before adding anything: a hand-broken config
        # must be reported as its own problem, not blamed on this block.
        parse(base or "", path)
        if args.unlink:
            if original == base:
                print(f"OK   {path}: no idev block")
                return 0
            parse(base or "", path)
            write_atomic(path, base)
            print(f"GONE {path}: removed the idev codex multi-agent block")
            return 0

        # A hand-written V2 config is valid too. Do not duplicate its table
        # (that would be illegal TOML) and do not overwrite a narrower cap the
        # person chose. This install only fills the absent/default case.
        has_block = marker_span(original.splitlines(), path) is not None
        if not has_block:
            existing = inspect(base, path)
            v2 = (parse(base or "", path).get("features") or {}).get("multi_agent_v2")
            if v2 is not None:
                if not existing:
                    if args.check:
                        print(f"OK   {path}: multi-agent v2 already configured by hand")
                    else:
                        print(f"OK   {path}: multi-agent v2 already configured; left unchanged")
                    return 0
                raise Refused(
                    f"{path}: features.multi_agent_v2 already exists and cannot spawn: "
                    + "; ".join(existing)
                    + "; set enabled = true and max_concurrent_threads_per_session >= 2 by hand"
                )

        desired = render(base)
        payload = parse(desired, path)
        problems = inspect(desired, path)
        if problems:
            raise Refused(f"{path}: rendered config still cannot spawn: " + "; ".join(problems))

        if original == desired:
            print(f"OK   {path}: multi-agent v2 on ({CHILD_SLOTS} child slots)")
            return 0

        if args.check:
            print(f"DRIFT {path}: codex multi-agent mode is not installed/current")
            print("      run: python3 scripts/codex-multi-agent-config.py")
            return 1

        write_atomic(path, desired)
        # Read back, so a successful exit means the file that is on disk now
        # parses and carries the expected settings -- not just that a write
        # returned without error.
        after = inspect(read(path), path)
        if after:
            raise Refused(f"{path}: wrote the block but the result failed verification: " + "; ".join(after))
        env = payload.get("features", {}).get("multi_agent_v2", {})
        print(f"OK   {path}: multi-agent v2 on ({CHILD_SLOTS} child slots)")
        print(f"     features.multi_agent_v2.max_concurrent_threads_per_session={env.get('max_concurrent_threads_per_session')}")
        print("HINT codex 重启会话后生效；并行分片仍由 fanout.py 的写集判定与导体留痕约束")
        return 0
    except Refused as exc:
        print(f"REFUSED {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
