"""Scene-driven tool hints: which optional external tool this step or stage
should reach for, read from references/tool-calls.yaml.

The table is the single source of "when" (one row per tool); the boundary
pages (external-tools.md and friends) stay the single source of "how".
Everything here is fail-open: a broken table, an unreadable ticket, or a
missing probe prints a WARN at most and returns fewer lines — optional advice
must never block a brief from composing (same contract as prior_art).
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

import safeyaml  # noqa: E402

TABLE = SCRIPTS_ROOT.parent / "references" / "tool-calls.yaml"


def _load() -> list[dict]:
    """The calls table; unreadable or malformed returns [] with one WARN."""
    try:
        data = safeyaml.mapping(TABLE) or {}
    except Exception as exc:  # noqa: BLE001 — optional advice must not block
        print(f"WARN 工具调度表读不了，本步没有可用工具提示: {exc}", file=sys.stderr)
        return []
    calls = data.get("calls")
    if not isinstance(calls, list):
        return []
    return [c for c in calls if isinstance(c, dict) and c.get("id")]


def _matches(entry: dict, kind: str, stage: str, repo: Path | None,
             goal_words: list[str]) -> bool:
    when = entry.get("when") if isinstance(entry.get("when"), dict) else {}
    kinds = [str(k) for k in when.get("kinds") or []]
    if not kinds:
        # A row without kinds would fire on every step — inert by design.
        return False
    if kind not in kinds and stage not in kinds:
        return False
    repo_has = [str(p) for p in when.get("repo_has") or []]
    if repo_has:
        if repo is None:
            return False
        if not all((repo / rel).exists() for rel in repo_has):
            return False
    goal_any = [str(w) for w in when.get("goal_any") or []]
    if goal_any:
        text = " ".join(goal_words)
        if not any(w in text for w in goal_any):
            return False
    return True


def _probe_ok(entry: dict) -> bool:
    """A declared probe binary must be on PATH; no probe field means always ok."""
    name = str(entry.get("probe") or "").strip()
    if not name:
        return True
    return shutil.which(name) is not None


def _goal_text(ticket: Path | None, feature: str) -> str:
    """The ticket's goal/items words, for goal_any matching. Best effort."""
    if ticket is None or not feature:
        return ""
    try:
        deliver = ticket / "deliver.yaml"
        if deliver.is_file():
            data = safeyaml.mapping(deliver) or {}
            goal = str(data.get("goal") or "")
            items = data.get("items") or []
            if isinstance(items, list):
                goal += " " + " ".join(str(i) for i in items)
            return goal
    except Exception:  # noqa: BLE001 — matching is optional advice
        pass
    return ""


def lines(kind: str, stage: str = "", repo: Path | None = None,
          ticket: Path | None = None, feature: str = "") -> list[str]:
    """Hint rows for this step's kind (or session's stage): 可用工具 lines.

    Empty list is a normal answer — no table match, or the probed tool is
    absent. Callers print nothing on empty.
    """
    if not kind and not stage:
        return []
    goal = _goal_text(ticket, feature)
    out: list[str] = []
    for entry in _load():
        try:
            if not _matches(entry, kind, stage, repo, [goal]):
                continue
            if not _probe_ok(entry):
                continue
            hint = str(entry.get("hint") or "").strip()
            boundary = str(entry.get("boundary") or "").strip()
            row = f"{entry.get('id')}"
            if hint:
                row += f" — {hint}"
            if boundary:
                row += f"（{boundary}）"
            out.append(row)
        except Exception as exc:  # noqa: BLE001 — one bad row never blocks the rest
            print(f"WARN 工具行 {entry.get('id')} 组不出来: {exc}", file=sys.stderr)
    return out
