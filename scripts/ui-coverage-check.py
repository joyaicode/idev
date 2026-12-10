#!/usr/bin/env python3
"""Fail if required inventory tokens are missing from e2e sources, and say how much is covered.

A token is covered when its text or id appears somewhere under e2e/flows or
e2e/helpers. The line reports the share, so "100%" is a number to read and
not a claim. Appearance is a weak proof — a selector may name a dialog and
never open it — so the number is a floor; what makes it mean something is
the playbook's checks, not this count."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def e2e_blob(e2e: Path) -> str:
    parts: list[str] = []
    for folder in ("flows", "helpers"):
        d = e2e / folder
        if not d.is_dir():
            continue
        for f in sorted(d.rglob("*")):
            if f.suffix in {".ts", ".js", ".cjs"}:
                parts.append(f.read_text(encoding="utf-8"))
    return "\n".join(parts)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--inventory", required=True)
    p.add_argument("--e2e", required=True)
    args = p.parse_args()
    inv = json.loads(Path(args.inventory).read_text(encoding="utf-8"))
    blob = e2e_blob(Path(args.e2e))
    missing = []
    required = []
    for tok in inv.get("tokens") or []:
        if not tok.get("required"):
            continue
        required.append(tok)
        needles = [x for x in (tok.get("id"), tok.get("text")) if x]
        if not needles:
            missing.append({"reason": "empty", "token": tok})
            continue
        if not any(n in blob for n in needles):
            missing.append({"needles": needles, "page": tok.get("page"), "wave": tok.get("wave")})
    unassigned = [t for t in required if t.get("required") and not t.get("wave")]
    # The share by kind, so "100%" is a number to read: a playbook can name
    # every button and never exercise a permission.
    by_kind: dict[str, list[int]] = {}
    for tok in required:
        cell = by_kind.setdefault(str(tok.get("kind") or "?"), [0, 0])
        cell[0] += 1
        if not any(tok is item.get("token") or (item.get("needles") and item["needles"][0] in (tok.get("id"), tok.get("text")))
                   for item in missing if "token" in item or "needles" in item):
            cell[1] += 1
    covered = len(required) - len(missing)
    print(
        f"coverage required={len(required)} covered={covered} missing={len(missing)} "
        f"unassigned_wave={len(unassigned)} percent={100.0 * covered / len(required) if required else 100.0:.0f}"
    )
    for kind, (total, got) in sorted(by_kind.items()):
        print(f"  {kind:8s} {got}/{total}")
    for item in missing[:50]:
        print("MISSING", json.dumps(item, ensure_ascii=False))
    for t in unassigned[:50]:
        print("UNASSIGNED", t.get("id") or t.get("text"), t.get("page"))
    return 1 if missing or unassigned else 0


if __name__ == "__main__":
    raise SystemExit(main())
