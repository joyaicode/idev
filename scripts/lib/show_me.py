"""Optional companion show-me: print an OPEN line when this stage writes
human-readable docs or stage summaries, so the conductor opens it without
being asked (docs/SKILL.md「何时与交付一起打开」).

Missing skill never blocks delivery — the line says HINT, not FAIL.
"""
from __future__ import annotations

from pathlib import Path

# Stages whose outputs are human-readable documents or stage summaries.
DOC_STAGES = frozenset(
    {
        "req-review",  # 人读规格
        "req",         # 拆解叙述（design.md 的输入）
        "arch",        # design.md 方案叙述
        "test",        # 阶段收口小结
        "s5",          # 产线文档（docs.backfill / docs.changelog）
    }
)


def skill_path() -> Path | None:
    home = Path.home()
    for base in (home / ".cursor" / "skills", home / ".agents" / "skills"):
        candidate = base / "show-me" / "SKILL.md"
        if candidate.is_file():
            return candidate
    return None


def lines(stage: str, scenario: str = "") -> list[str]:
    """OPEN line for show-me on doc-writing stages; empty otherwise.

    S5 (产线文档) has no stage of its own, so the scenario id carries it.
    """
    active = stage.strip() in DOC_STAGES or scenario.strip().upper() == "S5"
    if not active:
        return []
    path = skill_path()
    if path is None:
        # Optional companion: absent never blocks (portability-checklist #5).
        return ["HINT optional companion show-me missing (docs stage; not required)"]
    return ["OPEN %s" % path]
