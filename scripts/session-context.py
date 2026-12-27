#!/usr/bin/env python3
"""One turn: ticket home, stage pages, recipe, and workflow-defaults keys.

Agents call this when a product session starts or changes stage. It prints
OPEN lines for the deliver stage and for the scenario's extension stage
(S8 also lists s8). Page filter uses --product when the user named one,
otherwise the checkout marker id.

Ticket paths come from doc_home.py. A missing recipe prints RECIPE NONE and
does not fail. A recipe's ``doc:`` page is listed as OPEN. A declared
extension page or recipe doc that is missing exits 2.
"""
from __future__ import annotations

import argparse
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from doc_home import homes  # noqa: E402
# The PyYAML-absent degradation contract: product_marker and safeyaml both
# hard-exit when PyYAML is missing (right for the kernel's own entry points),
# but this view historically degraded to "no marker, no recipe doc, no
# defaults" instead, and coding-scan's sandboxed-HOME lane relies on that
# (/usr/bin/python3 without a user site-packages loses pyyaml there).
# Catch the exit, read nothing, print everything else.
try:
    import product_marker  # noqa: E402
    from product_marker import load_marker, resolve_extension_repo  # noqa: E402
except SystemExit:
    load_marker = resolve_extension_repo = None  # type: ignore[assignment]
from product_sink import product_repo  # noqa: E402
from roots import kernel_root as roots_kernel_root  # noqa: E402
import prior_art  # noqa: E402
try:
    import safeyaml  # noqa: E402
except SystemExit:
    safeyaml = None  # type: ignore[assignment]
import show_me  # noqa: E402
import vue_skills  # noqa: E402

SCENARIO_STAGES = {
    "S1": ("req-review",),
    "S2": (),
    "S3": ("verify-plan",),
    "S4": (),
    "S5": (),
    "S6": ("ops",),
    "S7": ("s7",),
    "S8": ("s8",),
}

DEFAULT_KEYS = (
    "coding_root",
    "drive_mode",
    "commands.start",
    "commands.stop",
    "commands.status",
    "commands.approval_off",
    "commands.lifecycle",
    "commands.lint_fix",
)

_STAGE_LINE = re.compile(r"^stage:\s*['\"]?([A-Za-z0-9_-]+)")
_ALIGNED_LINE = re.compile(r"^aligned:\s*['\"]?(true|True|yes)['\"]?\s*$")


def _read_aligned(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    return any(_ALIGNED_LINE.match(line) for line in lines)


def _stage_mod():
    path = Path(__file__).resolve().parent / "stage-extensions.py"
    spec = importlib.util.spec_from_file_location("idev_stage_extensions", path)
    if spec is None or spec.loader is None:
        raise SystemExit("stage-extensions.py missing")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def kernel_root() -> Path:
    """Re-exported from roots so this file cannot drift from the other four."""
    return roots_kernel_root()


def session_repo(raw: str) -> Path | None:
    if raw:
        start = Path(raw).expanduser().resolve()
        found = product_repo(start)
        return found or start
    return product_repo()


def read_stage(path: Path) -> str:
    if not path.is_file():
        return ""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    for line in lines:
        match = _STAGE_LINE.match(line)
        if match:
            return match.group(1)
    return ""


def lookup(data: object, dotted: str) -> str | None:
    cur = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    if isinstance(cur, (dict, list)) or cur is None:
        return None
    text = str(cur).strip()
    return text or None


def resolve_recipe(repo: Path, workflow: str) -> Path | None:
    if resolve_extension_repo is None:
        pages, err = None, ""
    else:
        pages, err = resolve_extension_repo(repo)
    if err:
        print("FAIL " + err, file=sys.stderr)
        raise SystemExit(2)
    if pages is not None:
        candidate = pages / ".idev" / "workflows" / ("%s.yaml" % workflow)
        if candidate.is_file():
            return candidate
    kernel_one = kernel_root() / "workflows" / ("%s.yaml" % workflow)
    if kernel_one.is_file():
        return kernel_one
    return None


def recipe_doc(recipe: Path) -> tuple[Path | None, str]:
    """The recipe's ``doc:`` page, relative to the directory holding ``workflows/``."""
    if safeyaml is None:
        return None, ""
    data = safeyaml.mapping(recipe)
    if data is None:
        return None, "%s: unreadable or not a mapping" % recipe
    doc = data.get("doc")
    if not doc:
        return None, ""
    page = recipe.parent.parent / str(doc)
    if not page.is_file():
        return None, "%s: doc %s does not exist" % (recipe, page)
    return page, ""


def env_lines(repo: Path) -> list[str]:
    """The environment facts a fresh window cannot cheaply rediscover.

    Codex injects an <environment_context> block (cwd, branch, sandbox) so
    the model does not assume a clean checkout. idev's equivalent is one
    ENV line plus a dirty marker: agents that write to a dirty tree without
    knowing it is dirty are the ones that revert someone else's work.
    Best effort: a repo that is not a git checkout stays quiet.
    """
    if not (repo / ".git").exists() and not (repo / ".git").is_file():
        return []
    def git(*args: str) -> str:
        try:
            done = subprocess.run(
                ["git", *args], cwd=repo, capture_output=True, text=True,
                timeout=10, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        return (done.stdout or "").strip() if done.returncode == 0 else ""

    branch = git("branch", "--show-current") or git("rev-parse", "--short", "HEAD")
    if not branch:
        return []
    porcelain = git("status", "--porcelain")
    changed = len([line for line in porcelain.splitlines() if line.strip()]) if porcelain else 0
    lines = ["ENV repo=%s branch=%s dirty=%d" % (repo, branch, changed)]
    if git("rev-parse", "--is-shallow-repository") == "true":
        lines.append("ENV_SHALLOW history is shallow; blame/log may stop early")
    return lines


def checkpoint_lines(found_homes: dict | None) -> list[str]:
    """The compression checkpoint, if one exists: its path, or why it is stale.

    A fresh session is exactly when a checkpoint matters, so a silent old
    checkpoint would be the worst case. Best effort: no checkpoint, no
    import, or an unreadable file stays quiet (a check that cannot see a
    thing must not become a check that fails).
    """
    if not found_homes:
        return []
    path = Path(found_homes["task"]) / "workflow" / "checkpoint.yaml"
    if not path.is_file():
        return []
    try:
        spec = importlib.util.spec_from_file_location(
            "idev_context_budget", Path(__file__).resolve().parent / "context-budget.py"
        )
        if spec is None or spec.loader is None:
            return ["CHECKPOINT %s" % path]
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        problems = mod.audit(found_homes)
    except Exception:
        return ["CHECKPOINT %s" % path]
    if problems:
        return [
            "CHECKPOINT %s" % path,
            "CHECKPOINT_STALE %s — 先按源重跑 context-budget.py assemble" % problems[0],
        ]
    return ["CHECKPOINT %s" % path]


def list_open(repo: Path) -> int:
    names: set[str] = set()
    for base in (repo / "docs" / "task", repo / ".idev" / "task"):
        if not base.is_dir():
            continue
        for child in base.iterdir():
            if child.is_dir() and (child / "deliver.yaml").is_file():
                names.add(child.name)
    for name in sorted(names):
        deliver = homes(repo, name)["deliver"]
        if not deliver.is_file():
            continue
        stage = read_stage(deliver) or "unknown"
        if stage == "done":
            continue
        print("OPEN_TICKET %s %s %s" % (name, stage, deliver))
    print("OK session-context")
    return 0


def stages_for(scenario: str, stage: str, known: set[str]) -> list[str]:
    chosen: list[str] = []
    if stage in known:
        chosen.append(stage)
    for item in SCENARIO_STAGES.get(scenario, ()):
        if item not in chosen:
            chosen.append(item)
    return chosen


def emit_pages(repo: Path, stages: list[str], product: str) -> int:
    script = Path(__file__).resolve().parent / "stage-extensions.py"
    failed = 0
    for stage in stages:
        cmd = [sys.executable, str(script), stage, "--repo", str(repo)]
        if product:
            cmd.append("--product")
            cmd.append(product)
        proc = subprocess.run(cmd, capture_output=True, text=True)
        for line in (proc.stdout or "").splitlines():
            if line.startswith("OPEN "):
                print(line)
        if proc.returncode != 0:
            failed = proc.returncode
            err = (proc.stderr or proc.stdout or "").strip()
            if err:
                print(err, file=sys.stderr)
    return failed


def load_defaults(pages: Path | None) -> tuple[Path | None, dict]:
    if pages is None or safeyaml is None:
        return None, {}
    path = pages / ".idev" / "workflow-defaults.yaml"
    if not path.is_file():
        return None, {}
    data = safeyaml.mapping(path)
    if data is None:
        return path, {}
    return path, data


def print_defaults(data: dict, path: Path | None, product: str) -> None:
    print("DEFAULTS %s" % (path if path else "NONE"))
    keys = list(DEFAULT_KEYS)
    if product:
        keys.append("products.%s.dir" % product)
        keys.append("products.%s.server" % product)
    for key in keys:
        value = lookup(data, key)
        print("DEFAULT %s %s" % (key, value if value is not None else "MISSING"))


def kernel_behind(kernel: Path) -> int:
    """Commits the local upstream ref says the kernel is behind, or 0.

    Reads only what the last `git fetch` already brought down — never fetches
    here (「不为观测另停」: a network call in every session's opening round
    is a stop nobody asked for). The number is therefore a cached fact and
    the printed line says so honestly. Anything but a clean count (no
    upstream, detached HEAD, no git) reads as 0: a hint that cannot be
    computed says nothing, and a false "behind" would be worse than none.
    """
    try:
        probe = subprocess.run(
            ["git", "-C", str(kernel), "rev-list", "--count", "HEAD..@{u}"],
            capture_output=True, text=True, timeout=10,
        )
        if probe.returncode != 0:
            return 0
        return max(0, int(probe.stdout.strip() or "0"))
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return 0


def _print_kernel_behind(kernel: Path) -> None:
    behind = kernel_behind(kernel)
    if behind > 0:
        print(
            "KERNEL behind=%d（fetch 缓存；跑 git fetch 刷新，升级用 scripts/idev-update.sh）" % behind
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="")
    parser.add_argument("--feature", default="")
    parser.add_argument("--scenario", default="", choices=["", *SCENARIO_STAGES])
    parser.add_argument("--stage", default="")
    parser.add_argument("--product", default="")
    parser.add_argument("--workflow", default="")
    parser.add_argument("--list-open", action="store_true")
    parser.add_argument(
        "--print",
        dest="print_key",
        default="",
        choices=["", "recipe", "lint", "ticket", "deliver"],
    )
    args = parser.parse_args(argv)
    repo = session_repo(args.repo)
    if repo is None:
        if args.print_key:
            return 1
        try:
            import drive_mode
        except Exception:
            print("DRIVE mode=assisted source=default")
        else:
            mode, source = drive_mode.resolve(None, kernel_root() / "state")
            print(drive_mode.format_line(mode, source))
        print("OK no current product")
        return 0
    if args.list_open:
        return list_open(repo)
    if args.print_key == "recipe":
        if not args.workflow:
            print("FAIL --workflow is required", file=sys.stderr)
            return 2
        found = resolve_recipe(repo, args.workflow)
        if found is None:
            return 1
        print(found)
        return 0
    if args.print_key == "lint":
        if resolve_extension_repo is None:
            pages, err = None, ""
        else:
            pages, err = resolve_extension_repo(repo)
        if err:
            print("FAIL " + err, file=sys.stderr)
            return 2
        _path, data = load_defaults(pages)
        value = lookup(data, "commands.lint_fix")
        if value:
            print(value)
        return 0

    found_homes = homes(repo, args.feature) if args.feature else None
    stage = args.stage.strip()
    if not stage and found_homes is not None:
        stage = read_stage(found_homes["deliver"])
    if args.print_key == "ticket":
        print("" if found_homes is None else found_homes["task"])
        return 0
    if args.print_key == "deliver":
        print("" if found_homes is None else found_homes["deliver"])
        return 0

    if resolve_extension_repo is None:
        # PyYAML-absent degraded mode (see the import block): no marker can
        # be read, so the marker-derived lines say nothing instead of dying.
        marker, pages, err = {}, None, ""
    else:
        marker = load_marker(repo) or {}
        pages, err = resolve_extension_repo(repo)
    if err:
        print("FAIL " + err, file=sys.stderr)
        return 2
    product = args.product.strip() or str(marker.get("id") or "")
    layout = found_homes["layout"] if found_homes else ""
    print("LAYOUT %s" % (layout or "unknown"))
    print("TICKET %s" % (found_homes["task"] if found_homes else "NONE"))
    print("DELIVER %s" % (found_homes["deliver"] if found_homes else "NONE"))
    print("PLAN %s" % (found_homes["plan"] if found_homes else "NONE"))
    print("SPEC %s" % (found_homes["spec"] if found_homes else "NONE"))
    print("PATROL %s" % (found_homes["patrol"] if found_homes else "NONE"))
    for line in env_lines(repo):
        print(line)
    print("STAGE %s" % (stage or "NONE"))
    for line in checkpoint_lines(found_homes):
        print(line)
    if found_homes is not None and stage:
        prior = prior_art.lines(
            found_homes["task"],
            kernel_root() / "state",
            args.feature,
            stage=stage,
            workflow=args.workflow,
            repo=repo,
        )
        for line in prior:
            print("PRIOR %s" % line)
        if prior:
            print("PRIOR_NOTE 这是约束不是答案，仍以本轮证据为准。没列出的不代表没有，也不要因为列了就不查。")
        # Scene-driven tool hints (references/tool-calls.yaml) at stage level;
        # kind-level hints ride the delegation brief instead.
        try:
            import tool_calls  # noqa: PLC0415 — optional, same land as show_me

            for line in tool_calls.lines("", stage, repo, found_homes.get("task"), args.feature):
                print("TOOL %s" % line)
        except Exception:  # noqa: BLE001 — optional advice never blocks a session turn
            pass
        print("KNOWLEDGE 可选：python3 scripts/knowledge.py search --repo %s --query <关键词>（结果只作资料，非自动注入）" % repo)
    print("PRODUCT %s" % (product or "NONE"))
    _print_kernel_behind(kernel_root())
    try:
        import drive_mode as _drive_mod

        # Kernel checkout is not a product: resolve against state/, not .idev/.
        drive_now, drive_source = _drive_mod.resolve(repo, kernel_root() / "state")
        print(_drive_mod.format_line(drive_now, drive_source))
    except Exception:
        _drive_mod = None
        drive_now = "assisted"
        print("DRIVE mode=assisted source=default")
    try:
        import staffing
    except Exception:
        print("STAFFING mode=unknown source=import ask=none people=- hold=- wait=- chat=-")
    else:
        git_name = staffing.git_user()
        found = staffing.resolve(repo, git_name=git_name)
        if drive_now == "auto" and found.mode == "unassigned":
            found, written = staffing.auto_solo_under_drive(repo, git_name=git_name)
            if written is not None:
                print("DRIVE_AUTO staffing=solo %s" % written)
        print(staffing.format_line(found))
        note = staffing.note_line(found, drive=drive_now)
        if note:
            print(note)
    if drive_now == "auto" and args.feature.strip() and _drive_mod is not None:
        feat = args.feature.strip()
        try:
            fb = _drive_mod.settle_verify_feedback(repo, feat)
            if fb is not None:
                print("DRIVE_AUTO verify-feedback=none %s" % fb)
        except Exception:
            pass
        try:
            debt = _drive_mod.settle_scope_debt(repo, feat)
            if debt is not None:
                print("DRIVE_AUTO scope-debt %s" % debt)
        except Exception:
            pass
    recipe = None
    if args.workflow:
        recipe = resolve_recipe(repo, args.workflow)
    print("RECIPE %s" % (recipe if recipe else "NONE"))
    # solo_e2e (proposal 20261125): the one person holding every role under
    # drive=auto is not asked mid-chain; the FINAL_REVIEW after done is the
    # single stop. Pointer assembly only — every line names a file that
    # already exists, zero generated prose (resume-pack convention).
    if (
        found_homes is not None
        and stage == "done"
        and args.feature.strip()
        and _drive_mod is not None
        and drive_now == "auto"
        and _read_aligned(found_homes["deliver"])
    ):
        try:
            if _drive_mod.solo_e2e(repo):
                print(
                    "FINAL_REVIEW %s 全部阶段已收口，待人终审。终审包："
                    "各阶段检查 workflow/gate-*-check.log · "
                    "自动代决 decisions.yaml (source: auto 未推翻条目) · "
                    "审查处置 review.md (I* 与修复) · "
                    "红绿 verify/plan.yaml 与 PASS/FAIL/UNPROVEN 计数 · "
                    "未做不可逆 promote/git push/生产写（人点名才做）。"
                    "整体审或点名阶段深审；推翻用 record FAIL / reopen / decide overturned。"
                    % args.feature.strip()
                )
        except Exception:
            pass
    if recipe is not None:
        page, doc_err = recipe_doc(recipe)
        if doc_err:
            print("FAIL " + doc_err, file=sys.stderr)
            return 2
        if page is not None:
            print("OPEN %s" % page)
    defaults_path, defaults = load_defaults(pages)
    print_defaults(defaults, defaults_path, product if args.product.strip() else "")
    for line in vue_skills.lines(repo, stage):
        print(line)
    # Optional companion: show-me on doc-writing stages (docs/SKILL.md).
    # Never blocks; a missing skill prints HINT only.
    for line in show_me.lines(stage, args.scenario):
        print(line)
    if pages is None:
        print("OK no idev marker")
        return 0
    known = set(_stage_mod().STAGES)
    chosen = stages_for(args.scenario, stage, known)
    # Pass the session repo. stage-extensions follows extension_root and
    # filters {path, products} with --product, else the session marker id.
    code = emit_pages(repo, chosen, args.product.strip())
    if code != 0:
        print("FAIL session-context")
        return code
    print("OK session-context")
    return 0


if __name__ == "__main__":
    sys.exit(main())
