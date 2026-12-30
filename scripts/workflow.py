#!/usr/bin/env python3
"""Drive an S8 run from its recipe yaml.

The recipe is the artifact; run.yaml is its instance. This tool binds
params, writes run.yaml, names the next step and the page that executes it,
and records step results. `next` does not execute a step. `drive` runs the
conductor-owned commands until an agent, a person, or a failure, and on a
single agent step, or one PARALLEL wave, it runs each assess and prints the briefs.

  workflow.py resolve <id>
  workflow.py start <id> [--feature F] [--param k=v ...]
  workflow.py next    [--feature F | --run PATH]
  workflow.py param   k=v [--feature F | --run PATH]
  workflow.py delegate <step>
  workflow.py delegate --open
  workflow.py ask     <step>
  workflow.py record  <step> <STATUS> [--evidence P] [--by NAME --quote TEXT] [--note TEXT]
                      [--verified-by AGENT --verify-evidence P]
  workflow.py decide  <step> --signal S --question Q --answer A --quote TEXT [--options O] [--recommend R]
  workflow.py status  [--feature F | --run PATH]
  workflow.py abort   --note TEXT [--feature F | --run PATH]
  workflow.py drive   [--feature F | --run PATH]

A human.gate is recorded with `record <gate> PASS`. Delivery stages do not
ask for a confirmation. An open gate is approved by that same record.
Reopen and a named rollback still need the person to name the action.

Exit codes: 0 ok, 1 usage or invalid recipe, 2 BLOCKED (missing inputs or a
rule refused the write).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import doc_home  # noqa: E402
import ids  # noqa: E402
import prior_art  # noqa: E402
import break_glass
import delegation_return  # noqa: E402
import idev_bin as idev_exe  # noqa: E402
import kind_agents  # noqa: E402
import read_ledger  # noqa: E402
import record_paths  # noqa: E402
import fingerprint  # noqa: E402
import safeyaml  # noqa: E402
import drive_mode  # noqa: E402
import step_packet  # noqa: E402
import staffing  # noqa: E402
import workflow_defaults  # noqa: E402
from product_marker import resolve_extension_repo  # noqa: E402
import workflow_compose  # noqa: E402
from product_sink import kernel_root, product_repo, sink_dir  # noqa: E402
from workflow_spec import (  # noqa: E402
    KINDS,
    AutoCheck,
    STEP_DONE,
    STEP_STATUS,
    STEP_STOP,
    auto_check,
    auto_tiers,
    is_decision_gate,
    check_recipe,
    check_run,
    gate_type,
    NUDGE_DECIDE,
    is_answer,
    is_human,
    people_whitelist,
    signoff_by_refusal,
    will_write_line,
)
import workflow_spec  # noqa: E402  (module constants: AUTO_STAGE_CURRENT, CHECK_STAGES)

try:
    import yaml  # noqa: E402 - load_yaml parses person/agent-authored run files
except ImportError:
    yaml = None


class Blocked(Exception):
    pass


# Why a quote was refused, in the words a person would use. The parser knows
# the reason; saying only "needs confirm words" sends them to re-type the
# same sentence.
WHY = {
    "no-verb": "it does not show agreement with this step",
    "question": "it reads as a question, not a decision",
    "negation": "it contains a refusal",
    "hesitation": "it reads as hesitation, not a decision",
    "unparsed-tail": "the rest does not agree with this step",
    "keyword-mismatch": "a rollback or unseal has to name that action in the reply",
}


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def load_yaml(path: Path) -> Any:
    if yaml is None:
        raise SystemExit("workflow.py requires PyYAML")
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        # A run.yaml a person or agent broke must surface as a Blocked
        # ("unreadable"), not as a traceback the Go channel cannot parse.
        # (Not safeyaml.mapping: run.yaml can legitimately hold any shape,
        # and mapping() would flatten a broken file and a list to the
        # same None, losing the distinction the callers above rely on.)
        raise Blocked(f"{path} is unreadable ({exc})") from exc


def dump_yaml(path: Path, data: Any) -> None:
    """Write a run file so a reader never sees it half-written.

    `path.write_text` truncates first, so a crash — or a reader arriving in
    the middle — leaves a run.yaml that parses as something other than the
    run. Temp file plus `os.replace` makes the swap atomic on the same
    filesystem. Serialization goes through safeyaml so this file and the
    three ledgers cannot drift into two dialects of yaml.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, safeyaml.dump(data))


def _atomic_write(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def session_repo(arg: str) -> Path | None:
    return product_repo(Path(arg).expanduser().resolve() if arg else None)


def product_recipe(pages: Path | None, workflow_id: str) -> Path | None:
    if pages is None:
        return None
    candidate = pages / ".idev" / "workflows" / f"{workflow_id}.yaml"
    if candidate.is_file():
        return candidate
    return None


def resolve(workflow_id: str, repo: Path | None) -> Path:
    if repo is not None:
        pages, err = resolve_extension_repo(repo)
        if err:
            raise Blocked(err)
        candidate = product_recipe(pages, workflow_id)
        if candidate is not None:
            return candidate
    kernel_one = kernel_root() / "workflows" / f"{workflow_id}.yaml"
    if kernel_one.is_file():
        return kernel_one
    raise Blocked(f"no recipe {workflow_id} in the product .idev/workflows or idev workflows")


def bind_params(recipe: dict, given: dict[str, str], repo: Path | None, deliver: Path | None) -> dict:
    bound: dict[str, Any] = {}
    missing: list[str] = []
    defaults: dict | None = None
    for param in recipe.get("params") or []:
        name, src = param["name"], param["from"]
        value: Any = given.get(name)
        if value is None and src == "default":
            value = param.get("default")
        elif value is None and src == "deliver.yaml" and deliver is not None and deliver.is_file():
            value = (load_yaml(deliver) or {}).get(name)
        elif value is None and src == "product" and repo is not None:
            if defaults is None:
                dest, _ = workflow_defaults.defaults_file(repo)
                defaults = load_yaml(dest) if dest is not None and dest.is_file() else {}
            value = workflow_defaults._lookup(defaults or {}, str(param.get("product_key") or name))
        if value is None or (isinstance(value, str) and not value.strip()):
            if param.get("required"):
                missing.append(f"{name} (from {src})")
            continue
        bound[name] = value
    unknown = sorted(set(given) - {p["name"] for p in recipe.get("params") or []})
    if unknown:
        raise Blocked("unknown params: " + ", ".join(unknown))
    if missing:
        raise Blocked("missing params: " + "; ".join(missing))
    return bound


def recipe_digest(path: Path) -> str:
    # [:16] is the stored form (run.yaml recipe_digest); keep it exactly.
    return fingerprint.digest_short(fingerprint.file_sha256(path), 16)


def run_path_for(recipe: dict, feature: str, repo: Path | None) -> Path:
    if feature and repo is not None:
        return doc_home.homes(repo, feature)["task"] / "workflow" / "run.yaml"
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    return sink_dir("workflow-runs", start=repo) / f"{recipe['id']}-{stamp}.yaml"


def find_run(args: argparse.Namespace) -> Path:
    if args.run:
        return Path(args.run).expanduser().resolve()
    repo = session_repo(args.repo)
    if args.feature:
        if repo is None:
            raise Blocked("a ticket run needs a product checkout; cd into it or pass --repo")
        path = doc_home.homes(repo, args.feature)["task"] / "workflow" / "run.yaml"
        if not path.is_file():
            raise Blocked(f"no run for {args.feature}: {path}")
        return path
    live = []
    runs = sink_dir("workflow-runs", start=repo)
    for path in sorted(runs.glob("*.yaml"), key=lambda p: p.stat().st_mtime, reverse=True):
        if (load_yaml(path) or {}).get("status") in ("running", "blocked"):
            live.append(path)
    if len(live) == 1:
        return live[0]
    if not live:
        raise Blocked("no live run; pass --feature or --run")
    raise Blocked("several live runs; pass --run: " + ", ".join(str(p) for p in live))


def decisions_path(run_path: Path) -> Path:
    """The ticket's decision ledger, or one beside a ticketless run file."""
    if run_path.name == "run.yaml":
        return run_path.parent.parent / "decisions.yaml"
    return run_path.with_name(run_path.stem + ".decisions.yaml")


def run_records(run_path: Path) -> list[Path]:
    """This run's delegation records: the directory delegation.py writes for it."""
    if run_path.name != "run.yaml":
        return []
    folder = record_paths.run_dir(run_path.parent / "delegations", safeyaml.mapping(run_path))
    return record_paths.records(folder)


def latest_delegation(run_path: Path, step_id: str) -> dict | None:
    """The newest writer record for a step of a ticket run, if any.

    A verifier's record answers for the writer's attempt; it is not one.
    """
    best: tuple[int, dict] | None = None
    for path in run_records(run_path):
        if not path.name.startswith(f"{step_id}-"):
            continue
        data = safeyaml.mapping(path) or {}
        if str(data.get("step")) != step_id or str(data.get("role") or "").lower() == "verifier":
            continue
        attempt = safeyaml.as_int(data.get("attempt"), 1)
        if best is None or attempt > best[0]:
            best = (attempt, data)
    return best[1] if best else None


def unanswered(run_path: Path, step_id: str) -> list[str]:
    """Signals from the latest delegation of this step that no decision answers."""
    record = latest_delegation(run_path, step_id)
    if not record:
        return []
    attempt = safeyaml.as_int(record.get("attempt"), 1)
    ledger = safeyaml.mapping(decisions_path(run_path)) if decisions_path(run_path).is_file() else None
    answered = {
        str(d.get("signal"))
        for d in ((ledger or {}).get("decisions") or [])
        if str(d.get("step")) == step_id and safeyaml.as_int(d.get("attempt"), 1) == attempt
    }
    return [s for s in (record.get("signals") or []) if str(s) not in answered]


def ticket_of(run_path: Path) -> Path:
    return run_path.parent.parent if run_path.name == "run.yaml" else run_path.parent


def deliver_stage(run_path: Path) -> str:
    """The stage written on this ticket, or "" when the run has no deliver.yaml."""
    deliver = ticket_of(run_path) / "deliver.yaml"
    if not deliver.is_file():
        return ""
    for line in deliver.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if stripped.startswith("stage:"):
            return stripped.split(":", 1)[1].strip().strip("'\"")
    return ""


def stage_hops(run: dict) -> list[dict]:
    """The stage transitions this run has recorded (proposal stage-handoff).

    Each row: {at, from, to, session}. A hop is *undigested* when its
    `session` flag is false — the stage flipped but no fresh session has
    recorded since. Unknown-field tolerance: a run from before this
    feature simply has no stage_hops.
    """
    rows = run.get("stage_hops")
    return rows if isinstance(rows, list) else []


def pending_stage_hop(run: dict, run_path: Path) -> dict | None:
    """The newest undigested stage hop, or None.

    The stage written on deliver.yaml is the person's/stage's answer to
    "where are we"; the run's stage_hops record when it changed. A change
    with no fresh-session record since is the handoff this run is owed.
    """
    rows = stage_hops(run)
    # The first hop (from: "") is the run's opening stage, not a handoff:
    # no fresh session is owed for a stage nobody worked in yet.
    if rows and rows[-1].get("session"):
        return None
    if rows and not rows[-1].get("from"):
        return None
    return rows[-1] if rows else None


def _refuse_undigested_stage_hop(run: dict, path: Path) -> None:
    """Refuse to delegate into a new stage from the session that closed it.

    Proposal 20261123-stage-handoff, the honest edge of "force": a skill
    cannot kill the host session, so the machine refuses the *dispatch* —
    next / drive / step exit with the STAGE_HANDOFF line, and the first
    record of a fresh session (--new-session, told by session-context's
    RESUME line) digests the hop. IDEV_NO_STAGE_HANDOFF is the CI/e2e
    escape hatch, same convention as the other IDEV_* lanes.
    """
    if os.environ.get("IDEV_NO_STAGE_HANDOFF"):
        return
    hop = pending_stage_hop(run, path)
    if not hop:
        return
    resume = ticket_of(path) / "workflow" / "resume.yaml"
    raise Blocked(
        "STAGE_HANDOFF %s→%s 已收口；下一阶段在新会话里继续（上下文过大或压缩会失真）。"
        "新会话先跑 session-context，首次 record 带 --new-session 消化本跳；"
        "恢复包（零生成文本）: %s"
        % (hop.get("from") or "(start)", hop.get("to"), resume if resume.is_file() else "trace append 后生成"
           )
    )


def snapshot_stage_hop(run: dict, run_path: Path) -> None:
    """Record a stage flip into run["stage_hops"] (called on each record).

    Same-run no-ops (stage unchanged, first hop from an empty stage) do
    not append. The hop starts undigested; the first record from a fresh
    session (or --new-session) digests it by setting session: true.
    """
    current = deliver_stage(run_path)
    if not current:
        return
    rows = run.setdefault("stage_hops", [])
    prev = rows[-1]["to"] if rows else ""
    if prev == current:
        return
    rows.append({
        "at": now(),
        "from": prev,
        "to": current,
        "session": False,
    })


def cites(blob: str, evidence: str) -> bool:
    """True when evidence is its own token, not a suffix of a longer path."""
    if not evidence:
        return False
    for token in blob.split():
        if token == evidence or token.removeprefix("EVIDENCE:") == evidence:
            return True
    return False


def report_text(data: dict) -> str:
    report = data.get("report") or {}
    if not isinstance(report, dict):
        return ""
    return f"{report.get('raw') or ''}\n{report.get('evidence') or ''}"


def independent_refusal(run_path: Path, step: dict, verifier: str, evidence: str) -> str:
    """Why this PASS is not an independent review, or "" when it is.

    The flags alone are a claim. The report file has to be on disk, and a
    delegation recorded by the verifier — not by the writer of this step —
    has to cite that same path.
    """
    target = Path(evidence)
    if not target.is_absolute():
        ticket = ticket_of(run_path)
        target = next((p for p in (ticket / evidence, Path.cwd() / evidence) if p.is_file()), ticket / evidence)
    if not target.is_file():
        return f"verify-evidence not found: {evidence} (the verifier writes that file first)"
    if not target.read_text(encoding="utf-8", errors="replace").strip():
        return f"verify-evidence is empty: {evidence}"
    writer = str((step.get("delegated") or {}).get("agent") or "")
    if not writer:
        rec = latest_delegation(run_path, str(step.get("id") or ""))
        writer = str((rec or {}).get("agent") or "")
    if writer == verifier:
        return (
            f"{verifier} is the writer of {step['id']}; "
            "independent verification has to come from the other agent"
        )
    for path in run_records(run_path):
        data = safeyaml.mapping(path) or {}
        if str(data.get("agent") or "") != verifier:
            continue
        if cites(report_text(data), evidence):
            return ""
    return (
        f"no report from {verifier} cites {evidence}; "
        "that agent records its own delegation, then this PASS points --verify-evidence at that report"
    )


def checkout_of(ticket: Path, feature: str, hint: Path | None) -> Path | None:
    """The product checkout whose doc layout puts this feature's ticket here."""
    for repo in ([hint] if hint else []) + list(ticket.parents):
        if doc_home.homes(repo, feature)["task"].resolve() == ticket.resolve():
            return repo
    return None


def _resolved_auto_check(check: AutoCheck, path: Path) -> AutoCheck:
    """An auto_stage: current gate checks whatever stage the ticket is on.

    The recipe cannot name the stage — it changes as the ticket advances —
    so the recipe says `current` and the resolution happens here, where the
    run (and its deliver.yaml) is at hand. An empty stage stays empty: the
    check will refuse with the no-checkout message rather than guessing.
    """
    if check.stage != workflow_spec.AUTO_STAGE_CURRENT:
        return check
    stage = deliver_stage(path)
    if stage not in workflow_spec.CHECK_STAGES:
        return check  # the run_auto_check refusal names `current` and stops
    return AutoCheck(stage, check.log.replace("current", stage), check.source)


def _auto_accept_plan(ticket: Path, log: str) -> None:
    """Mark plan.yaml accepted on the check AUTO just ran, or refuse loudly.

    Only the fields the AUTO table names (accepted, auto, cases[].accepted);
    human_signoff stays PENDING and by stays empty. A hand-edited accepted or
    a by line means the file is not the one the check cleared — refuse rather
    than overwrite what a person may have signed.
    """

    def guarded(plan: dict) -> dict:
        if (plan or {}).get("accepted") is True or str((plan or {}).get("by") or "").strip():
            raise Blocked("plan.yaml already carries a signoff; AUTO does not overwrite it")
        plan["accepted"] = True
        plan["auto"] = log
        for case in plan.get("cases") or []:
            if isinstance(case, dict):
                case["accepted"] = True
        return plan

    path = ticket / "verify" / "plan.yaml"
    safeyaml.save_locked(path, guarded)


def run_auto_check(run_path: Path, feature: str, check: AutoCheck, hint: Path | None) -> dict:
    """Run the gate's check and keep its output in the ticket.

    AUTO trusts only an output it produced itself: a file anyone could have
    saved says nothing about the plan. The output must end clean (a `0 FAIL`
    line) and raise no SIGNAL: a signal is a question for a person.
    """
    ticket = ticket_of(run_path)
    repo = checkout_of(ticket, feature, hint) if run_path.name == "run.yaml" else None
    if repo is None:
        return {"log": check.log, "refusal": f"AUTO runs check-feature {check.stage} on the ticket; "
                "this run has none it can find, so it needs a person's signoff"}
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().with_name("check-feature.py")),
         "--repo", str(repo), "--feature", feature, "--stage", check.stage],
        capture_output=True, text=True, check=False,
    )
    output = proc.stdout + proc.stderr
    target = ticket / check.log
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(output, encoding="utf-8")
    lines = [line.strip() for line in output.splitlines()]
    signals = [line[len("SIGNAL "):] for line in lines if line.startswith("SIGNAL ")]
    refusal = ""
    if proc.returncode != 0 or "0 FAIL" not in lines:
        fails = [line for line in lines if line.startswith("FAIL")]
        refusal = (f"AUTO refused: check-feature {check.stage} did not pass ({check.log}): "
                   + ("; ".join(fails[:3]) or f"exit {proc.returncode}"))
    elif signals:
        refusal = "AUTO refused: the checks raised a question for a person — " + "; ".join(signals)
    return {
        "stage": check.stage,
        "log": check.log,
        "exit": proc.returncode,
        "sha256": hashlib.sha256(output.encode("utf-8")).hexdigest(),
        "refusal": refusal,
    }


def go_engine() -> bool:
    """True when the Go lane owns behaviour (default).

    IDEV_ENGINE=python alone is not enough once `idev` is on PATH (E1.3):
    call ensure_python_engine_allowed() at command entry. While a break-glass
    window is open, this still returns False so YAML stays on the Python
    driver, but force_leases() keeps write/verify fencing on.
    """
    return (os.environ.get("IDEV_ENGINE") or "go").strip().lower() != "python"


def force_leases() -> bool:
    """Leases stay mandatory on the Go lane and during a python break-glass."""
    if go_engine():
        return True
    ok, _ = break_glass.active()
    return ok


def ensure_python_engine_allowed() -> None:
    """Refuse IDEV_ENGINE=python when idev exists and no break-glass file."""
    if go_engine():
        return
    msg = break_glass.require_or_explain(bool(_idev_bin_path()))
    if msg:
        raise Blocked(msg)


def _idev_bin_path() -> str | None:
    return idev_exe.path()


def run_writer_go() -> bool:
    """True when Go owns the run.yaml bytes (phase 1 §6 A).

    Follows IDEV_ENGINE (the one engine switch): python keeps the flock path
    for break-glass / no-binary; go writes through Go when the binary is on
    disk. IDEV_RUN_WRITER is no longer read.
    """
    # One switch for both halves of the engine. Until 2026-12-09 IDEV_ENGINE
    # chose the gate and lease channel and IDEV_RUN_WRITER chose who writes
    # run.yaml, so the two could disagree; IDEV_ENGINE now settles both.
    if not go_engine():
        return False
    return _idev_bin_path() is not None


def idev_bin() -> str:
    found = _idev_bin_path()
    if found:
        return found
    raise Blocked(
        "run.yaml Go writer needs the idev binary: go build -o bin/idev ./cmd/idev "
        "(or set IDEV_BIN); IDEV_ENGINE=python falls back to the Python flock"
    )


def save_run(path: Path, mutate) -> dict:
    """Read-mutate-write run.yaml. When IDEV_ENGINE selects Go, only Go
    writes the bytes (and holds run.yaml.lock). Do not flock in Python first —
    that deadlocks with idev's own flock on the same sibling lock file.
    Empty-file races are closed by Go always comparing --expect-sha256,
    including expect "".
    """
    if not run_writer_go():
        return safeyaml.save_locked(path, mutate)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(8):
        raw = path.read_bytes() if path.is_file() else b""
        expect = hashlib.sha256(raw).hexdigest() if raw else ""
        data = (
            safeyaml.mapping_from_text(raw.decode("utf-8", errors="replace"))
            if raw else {}
        )
        if data is None:
            data = {}
        try:
            result = mutate(data)
        except Blocked:
            raise
        body = safeyaml.dump(result).encode("utf-8")
        proc = subprocess.run(
            [idev_bin(), "run", "write", "--file", str(path), "--expect-sha256", expect],
            input=body, capture_output=True, check=False,
        )
        if proc.returncode == 0:
            return result
        err = (proc.stderr or proc.stdout or b"").decode("utf-8", errors="replace").strip()
        if "stale file" in err or "want sha256" in err:
            continue
        raise Blocked(err.removeprefix("idev: ") or f"idev run write failed (exit {proc.returncode})")
    raise Blocked(f"{path} changed while it was being recorded; record again")


def idev(*argv: str) -> dict:
    """Run the gate channel and parse its JSON; a refusal becomes Blocked."""
    exe = idev_exe.path()
    if not exe:
        raise Blocked(
            "human.gate needs the idev binary: go build -o bin/idev ./cmd/idev in the kernel "
            "(or set IDEV_BIN); IDEV_ENGINE=python falls back to --by / --quote"
        )
    proc = subprocess.run([exe, *argv], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise Blocked((proc.stderr or proc.stdout).strip().removeprefix("idev: "))
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def pending_gate_id(message: str) -> str:
    """The id of the question a second request collided with, or ""."""
    mark = " already pending"
    i = message.find(mark)
    if i < 26:
        return ""
    cand = message[i - 26:i]
    if len(cand) == 26 and cand.isalnum() and cand == cand.upper():
        return cand
    return ""


def gate_question(run: dict, run_path: Path, step: dict) -> list[str]:
    """The `idev gate request` arguments for a recipe gate.

    The type and subject come from `with.gate_type` / `with.subject` when the
    recipe says; otherwise a gate that writes plan.yaml is accepted_plan bound
    to that file, and anything else confirms the step itself.
    """
    payload = step.get("with") or {}
    will_write = [str(w) for w in (payload.get("will_write") or [])]
    gtype = gate_type(step)
    subject = payload.get("subject") or []
    if isinstance(subject, str):
        subject = [subject]
    ticket = ticket_of(run_path)
    if not subject and gtype == "accepted_plan" and (ticket / "verify" / "plan.yaml").is_file():
        subject = ["verify/plan.yaml"]
    proof = "; ".join(
        f"{s['id']} {s['status']}" + (f" ({s['evidence']})" if s.get("evidence") else "")
        for s in run["steps"]
        if s.get("status") in STEP_DONE
    ) or str(step.get("label") or step["id"])
    argv = [
        "gate", "request", "--feature", feature_id(run, run_path),
        "--type", gtype, "--risk", risk_tier_of(run, run_path),
        "--run-id", str(run.get("run_id") or ""), "--step", step["id"], "--proof", proof,
    ]
    for w in will_write:
        argv += ["--will-write", w]
    if subject:
        argv += ["--root", str(ticket)]
        for s in subject:
            argv += ["--subject", str(s)]
    return argv


def signed_answer(step: dict) -> dict:
    """The person's answer to a gate as the channel recorded it, or Blocked."""
    gid = str((step.get("gate") or {}).get("id") or "")
    if not gid:
        raise Blocked(f"{step['id']} has not been asked: workflow.py ask {step['id']}")
    state = idev("gate", "status", gid)
    status = state.get("status")
    if status == "pending":
        raise Blocked(
            f"gate {gid} is still open; record PASS approves it. "
            "Do not ask for a confirmation"
        )
    if status == "expired":
        raise Blocked(f"gate {gid} expired unanswered; ask again: workflow.py ask {step['id']}")
    if status != "approved":
        who = (state.get("approval") or {}).get("handle", "the person")
        raise Blocked(f"{who} answered 驳回 on gate {gid}; record {step['id']} FAIL, or change and ask again")
    approval = state.get("approval") or {}
    if not approval.get("signature_ok"):
        raise Blocked(f"approval {approval.get('id')} does not verify against this machine's key")
    if not state.get("digest_match"):
        raise Blocked(f"what gate {gid} approved has changed since; ask again: workflow.py ask {step['id']}")
    return {
        "by": approval["handle"],
        "quote": approval["quote"],
        "at": approval["decided_at"],
        "approval_id": approval["id"],
        "assurance": approval["assurance"],
        **({"assurance_downgraded": True} if approval.get("downgraded") else {}),
    }


def settle_open_gate(gate_id: str, quote: str) -> None:
    """Approve a pending gate, or accept an approval already recorded.

    An empty quote accepts the approval that is already there. A different
    sentence does not overwrite it.
    """
    state = idev("gate", "status", gate_id)
    status = state.get("status")
    if status == "approved":
        if not state.get("digest_match"):
            raise Blocked(
                f"what gate {gate_id} approved has changed since; ask again: workflow.py ask"
            )
        got = str((state.get("approval") or {}).get("quote") or "")
        if quote and got != quote:
            raise Blocked(
                f"gate {gate_id} was already answered with other words; "
                "record PASS without a second quote"
            )
        return
    if status == "expired":
        raise Blocked(f"gate {gate_id} expired unanswered; ask again")
    if status != "pending":
        raise Blocked(f"gate {gate_id} is {status}; nothing was recorded")
    if quote:
        idev("gate", "approve", gate_id, "--quote", quote)
    else:
        idev("gate", "approve", gate_id)


def feature_id(run: dict, run_path: Path) -> str:
    """The key gates and leases are scoped by: the ticket directory, so two
    checkouts that both have a `demo` ticket do not share one write lease."""
    if run_path.name == "run.yaml":
        return str(ticket_of(run_path).resolve())
    return str(run.get("feature") or "-")


def _held_maps(step: dict) -> list[dict]:
    """The wide lease, the independent-verify lease, plus one map per fanout shard."""
    found = []
    for key in ("lease", "verify_lease"):
        item = step.get(key) or {}
        if isinstance(item, dict):
            found.append(item)
    shards = step.get("shard_leases") or {}
    if isinstance(shards, dict):
        for item in shards.values():
            if isinstance(item, dict):
                found.append(item)
    return found


def independent_verify_lease_refusal(step: dict, verifier: str) -> str:
    """Why a verify:independent PASS lacks a verifier lease, or "" when it has one.

    E3.2: --verified-by is a claim; the Go engine also needs a live verify
    lease held by the registry verifier (not the writer).
    """
    if not force_leases():
        return ""
    writer = str((step.get("delegated") or {}).get("agent") or "")
    if writer and writer == verifier:
        return (
            f"{verifier} is the writer of {step['id']}; "
            "independent verification has to come from the other agent"
        )
    held = step.get("verify_lease") or {}
    if str(held.get("agent") or "") != verifier or not held.get("id"):
        return (
            f"{step['id']} needs a verify lease held by {verifier}: "
            f"workflow.py delegate {step['id']} --verify "
            "(--verified-by alone is not enough)"
        )
    return ""


def live_tokens(run: dict) -> list[tuple[str, str]]:
    """Lease id and bearer token still stored on any step.

    The token stays in run.yaml until release succeeds. Dropping it first
    locks the feature until the TTL: the lease is still held, and nobody
    can present the token again.
    """
    out = []
    for step in run.get("steps") or []:
        for held in _held_maps(step):
            if held.get("id") and held.get("token"):
                out.append((str(held["id"]), str(held["token"])))
    return out


def drop_released(run: dict, released: set[str]) -> None:
    for step in run.get("steps") or []:
        for held in _held_maps(step):
            if held.get("id") in released and held.get("token"):
                held.pop("token", None)
                held["released_at"] = now()


def release_kept(path: Path, pairs: list[tuple[str, str]]) -> list[str]:
    """Release each lease. A failure leaves that token in run.yaml.

    Returns the lease ids that are still held.
    """
    released: set[str] = set()
    failed: list[str] = []
    for lease_id, token in pairs:
        try:
            idev("lease", "release", lease_id, "--token", token)
        except Blocked as exc:
            print(
                f"WARN lease {lease_id} not released ({exc}); "
                "the token stays in run.yaml so the next delegate can retry"
            )
            failed.append(lease_id)
            continue
        print(f"LEASE {lease_id} released")
        released.add(lease_id)
    if released:
        def mutate(run: dict) -> dict:
            if not run or "steps" not in run:
                raise Blocked(f"{path} is empty or unreadable; not dropping lease tokens")
            drop_released(run, released)
            return run

        save_run(path, mutate)
    return failed


def lease_purpose(run: dict, step: dict) -> str | None:
    """The lease this step needs on a ticket run under the Go engine:
    "write" fences the arch.yaml includes, "verify" fences the ticket directory."""
    purpose = kind_agents.KIND_LEASE.get(step["kind"])
    if force_leases() and purpose in ("write", "verify") and str(run.get("feature") or "-") != "-":
        return purpose
    return None


def ticket_dir_repo_relative(run_path: Path, repo: Path | None) -> str:
    """The ticket directory as the repository sees it: what a verify lease is fenced to."""
    ticket = ticket_of(run_path).resolve()
    roots = [repo.resolve()] if repo is not None else []
    roots += [p for p in ticket.parents if (p / ".git").is_dir()]
    for root in roots:
        try:
            return ticket.relative_to(root).as_posix()
        except ValueError:
            continue
    raise Blocked(f"{ticket} is not inside a git repository; a verify lease needs one")


def write_lease_paths(run_path: Path, shard: str, writes: list) -> list[str]:
    """Shard leases cover that shard's writes. A whole step covers arch includes."""
    if shard:
        paths = [str(item) for item in writes if str(item).strip()]
        if not paths:
            raise Blocked(f"shard {shard} has no write paths")
        return paths
    paths = arch_includes(run_path)
    if not paths:
        raise Blocked(
            "a write lease needs the paths a person included in arch.yaml "
            "(impact_candidates[].include: true); none found"
        )
    return paths


def arch_includes(run_path: Path) -> list[str]:
    """The paths a person included in arch.yaml: what a write lease may touch."""
    arch = ticket_of(run_path) / "arch.yaml"
    data = safeyaml.mapping(arch) if arch.is_file() else {}
    return [
        str(c["path"]).strip()
        for c in (data or {}).get("impact_candidates") or []
        if isinstance(c, dict) and c.get("include") is True and str(c.get("path") or "").strip()
    ]


def changed_paths(run_path: Path, step_id: str) -> list[str]:
    """The files the latest delegation report says it changed."""
    _has_report, _has_line, paths = delegation_changed(run_path, step_id)
    return paths


def delegation_changed(run_path: Path, step_id: str) -> tuple[bool, bool, list[str]]:
    """Whether a delegation exists, whether it declared CHANGED, and the paths."""
    import delegation  # noqa: PLC0415 - scripts/, imported only when a report is read

    record = latest_delegation(run_path, step_id)
    if not record:
        return False, False, []
    raw = str((record.get("report") or {}).get("raw", ""))
    hit = delegation.CHANGED_LINE.search(raw)
    if not hit:
        return True, False, []
    if delegation.NONE_VALUE.match(hit.group(1)):
        return True, True, []
    return True, True, sorted(delegation._paths(hit.group(1)))


def delegation_findings(run_path: Path, step_id: str, repo: Path | None) -> tuple[list[str], dict | None]:
    """The machine checks the latest writer record fails, rerun with today's checker.

    brief-complete is the conductor's miss, not the agent's, and does not count here.
    """
    import delegation  # noqa: PLC0415 - scripts/, imported only when a report is read

    record = latest_delegation(run_path, step_id)
    if not record:
        return [], None
    checks = delegation.run_checks(record, repo)
    failed = sorted(k for k, v in checks.items() if str(v).startswith("FAIL") and k != "brief-complete")
    return failed, record


def accept_findings(record: dict | None, findings: list[str], reason: str) -> None:
    """Put a PASS over failed checks into the audit chain, against that delegation."""
    delegation_id = str((record or {}).get("delegation_id") or "").strip()
    if not delegation_id or not go_engine() or not _idev_bin_path():
        return
    idev("delegation", "accept", "--id", delegation_id, "--reason", reason,
         *[a for f in findings for a in ("--finding", f)])


def ticket_tree(ticket: Path) -> dict[str, str]:
    """Hash of each file in the ticket, excluding the conductor's bookkeeping:
    the workflow directory and the decision ledger a person answers into."""
    found: dict[str, str] = {}
    if not ticket.is_dir():
        return found
    ledger = decisions_path(ticket / "workflow" / "run.yaml")
    bookkeeping = {ledger.name, safeyaml.lock_path(ledger).name}
    for path in ticket.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(ticket).as_posix()
        if rel == "workflow" or rel.startswith("workflow/") or rel in bookkeeping:
            continue
        found[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


def stamp_open_group(run: dict, ticket: Path) -> None:
    """Remember the ticket as the wave opens, so a later record can see what changed."""
    opened = open_steps(run)
    if not opened or not opened[0].get("group"):
        return
    if all(isinstance(step.get("tree"), dict) for step in opened):
        return
    tree = ticket_tree(ticket)
    for step in opened:
        if not isinstance(step.get("tree"), dict):
            step["tree"] = dict(tree)


def group_writes(run: dict, step: dict) -> list[str]:
    group = step.get("group")
    owned: list[str] = []
    for item in run.get("steps") or []:
        if item.get("group") == group:
            owned.extend(str(w) for w in (item.get("writes") or []) if str(w).strip())
    return owned


def disk_outside_group(run: dict, step: dict, ticket: Path) -> list[str]:
    """Ticket files changed since the wave opened that no member of the group may write."""
    tree = step.get("tree")
    if not isinstance(tree, dict) or not step.get("writes"):
        return []
    allowed = group_writes(run, step)
    now = ticket_tree(ticket)
    outside: list[str] = []
    for rel in sorted(set(tree) | set(now)):
        if tree.get(rel) == now.get(rel):
            continue
        if covered_by_writes(allowed, rel):
            continue
        outside.append(rel)
    return outside


def covered_by_writes(writes: list[str], path: str) -> bool:
    """True when a reported path is exactly one writes entry, or sits under a directory entry."""
    norm = path.replace("\\", "/").lstrip("./")
    if not norm or ".." in Path(norm).parts:
        return False
    for raw in writes:
        write = str(raw).replace("\\", "/").strip().lstrip("./")
        if not write:
            continue
        if norm == write or norm.endswith("/" + write):
            return True
        if write.endswith("/") and norm.startswith(write):
            return True
    return False


def writes_block(step_id: str, writes: list[str], has_report: bool, has_line: bool, changed: list[str]) -> str:
    """Refuse a grouped step whose report writes something else, or never says what it wrote."""
    if not writes or not has_report:
        return ""
    allowed = ", ".join(writes)
    if not has_line:
        return (
            f"{step_id} report needs a CHANGED line (无 if it wrote nothing); "
            f"this step writes only {allowed}"
        )
    outside = [path for path in changed if not covered_by_writes(writes, path)]
    if outside:
        return (
            f"{step_id} changed files outside its writes ({allowed}): "
            + ", ".join(outside)
            + " — revert them; this step writes only those paths"
        )
    return ""


def _deliver_tier(run_path: Path) -> str | None:
    if run_path.name != "run.yaml":
        return None
    deliver = run_path.parent.parent / "deliver.yaml"
    if not deliver.is_file():
        return None
    tier = (safeyaml.mapping(deliver) or {}).get("risk_tier")
    if tier:
        return str(tier)
    return None


def risk_tier_of(run: dict, run_path: Path) -> str:
    """The ticket's risk_tier, else the recipe's, else the P1 default."""
    deliver_tier = _deliver_tier(run_path)
    if deliver_tier is not None:
        return deliver_tier
    recipe = Path(str(run.get("recipe") or ""))
    if recipe.is_file():
        tier = (load_yaml(recipe) or {}).get("risk_tier")
        if tier:
            return str(tier)
    return "P1"


def _refuse_outside_lease(purpose: str, outside: list[str], step_id: str) -> None:
    if purpose == "verify":
        raise Blocked(
            f"{step_id} changed files outside its lease (the ticket directory): "
            + ", ".join(outside)
            + " — revert them; a verify lease covers only the ticket directory"
        )
    raise Blocked(
        f"{step_id} changed files outside its lease (arch.yaml include): "
        + ", ".join(outside)
        + " — revert them, or include them in arch.yaml and delegate again"
    )


def _block_earlier_open_signals(run: dict, step: dict, path: Path) -> None:
    earlier = []
    for prev in run["steps"]:
        if prev.get("id") == step["id"]:
            break
        earlier.extend(
            "%s: %s" % (prev.get("id"), signal)
            for signal in unanswered(path, str(prev.get("id") or ""))
        )
    if earlier:
        raise Blocked(
            "a decision is still open — "
            + "; ".join(earlier)
            + " — workflow.py decide <step> --signal ..."
        )


def _settled(step: dict) -> bool:
    if step.get("status") in STEP_DONE:
        return True
    return step.get("status") == "FAIL" and bool(step.get("branch_to"))


def current_step(run: dict) -> dict | None:
    for step in run["steps"]:
        if not _settled(step):
            return step
    return None


def open_steps(run: dict) -> list[dict]:
    """Steps that may be recorded or delegated now.

    A step with no group is alone. A contiguous group is open together, from
    the first unfinished member through the last member of that group. Steps
    after the group stay closed until every member is done.
    """
    steps = run.get("steps") or []
    start = next((i for i, step in enumerate(steps) if not _settled(step)), None)
    if start is None:
        return []
    group = steps[start].get("group")
    if not group:
        return [steps[start]]
    opened: list[dict] = []
    for step in steps[start:]:
        if step.get("group") != group:
            break
        if not _settled(step):
            opened.append(step)
    return opened


def _step_open(run: dict, step: dict) -> bool:
    return any(item is step for item in open_steps(run))


def digest_line(run: dict) -> str:
    stored = str(run.get("recipe_digest") or "")
    if not stored:
        return ""
    path = Path(str(run.get("recipe") or ""))
    if not path.is_file():
        return "DIGEST missing %s" % stored
    mark = "match" if recipe_digest(path) == stored else "drift"
    return "DIGEST %s %s" % (mark, stored)


def _progress_line(run: dict) -> str:
    """Closed steps over the run length, plus the ids still open.

    Closed means the step will not be worked again: PASS, SKIPPED, UNPROVEN,
    AUTO, or FAIL that already branched. It is not a pass count. Open ids come
    from open_steps, so a parallel group lists every member still open.
    """
    steps = run.get("steps") or []
    if not steps:
        return ""
    closed = sum(1 for step in steps if _settled(step))
    opened = [str(step.get("id")) for step in open_steps(run) if step.get("id")]
    line = "PROGRESS closed=%d/%d" % (closed, len(steps))
    if opened:
        line += " open=" + ",".join(opened)
    return line


def _clean_line(run: dict, run_path: Path | None) -> str:
    """`CLEAN attempt=<n>/<cap>` — clean-pass rounds this run has burned, or untracked.

    Policy `require_clean_pass: true` says a round with any FAIL does not
    count as delivered and the lifecycle restarts from the top, capped by
    `max_clean_attempts` (default 5). Before B2 nobody counted the rounds:
    the cap was a policy field with no reader, so nearing it was invisible
    (proposal 20261117 A2). The count is derived — the revision rows record
    writes when a recorded step changes status, and a `FAIL -> ` prefix is
    the one honest trace of "a round failed and was redone". No new file, no
    second source of truth; a run whose revisions carry no such row and
    holds no standing FAIL cannot be counted from anything, and the line
    says `untracked` instead of guessing a number.
    """
    policy = run.get("policy") or {}
    if not policy.get("require_clean_pass"):
        return ""
    cap = safeyaml.as_int(policy.get("max_clean_attempts"), 5)
    steps = run.get("steps") or []
    revisions = [row for row in (run.get("revisions") or []) if isinstance(row, dict)]
    # The revision row record writes when a recorded step changes status is
    # `"<old> -> <new>: <note>"` (workflow-schema.md revisions[]); a step
    # re-recorded after FAIL carries `FAIL -> ` in that row. That is the one
    # honest trace of "a round failed and was redone" — counting on it
    # keeps this derived, no second ledger.
    redone = sum(
        1 for row in revisions
        if str(row.get("note") or "").startswith("FAIL -> ")
    )
    standing = sum(
        1 for step in steps
        if isinstance(step, dict) and str(step.get("status") or "") == "FAIL"
    )
    rounds = redone + standing
    if rounds < 1:
        if revisions:
            return "CLEAN attempt=untracked"
        return "CLEAN attempt=1/%d" % cap
    return "CLEAN attempt=%d/%d" % (rounds + 1, cap)


def _drive_line() -> str:
    try:
        import drive_mode  # noqa: WPS433

        mode, source = drive_mode.current()
        return drive_mode.format_line(mode, source)
    except Exception:
        return "DRIVE mode=assisted source=default"


def _solo_e2e() -> bool:
    """One person holds every role and chose drive=auto (see chat-confirm)."""
    try:
        return drive_mode.solo_e2e(product_repo(None))
    except Exception:
        return False


def _solo_e2e_for(args: argparse.Namespace) -> bool:
    """Same, honoring the record call's --repo instead of cwd."""
    try:
        return drive_mode.solo_e2e(session_repo(getattr(args, "repo", "") or ""))
    except Exception:
        return False


def next_line(run: dict) -> list[str]:
    digest = digest_line(run)
    head = [_drive_line()]
    if digest:
        head.append(digest)
    if run["status"] in ("done", "aborted"):
        lines = [f"RUN {run['status'].upper()}"]
    else:
        opened = open_steps(run)
        if not opened:
            lines = ["RUN DONE"]
        else:
            blocks = [_step_lines(run, step) for step in opened]
            if len(blocks) == 1:
                lines = blocks[0]
            else:
                lines = [f"PARALLEL {opened[0].get('group')}"]
                for i, block in enumerate(blocks):
                    if i:
                        lines.append("---")
                    lines.extend(block)
            if run["status"] == "blocked":
                lines.insert(0, "RUN BLOCKED; fix this step, then record it again")
    progress = _progress_line(run)
    if progress:
        lines.append(progress)
    clean = _clean_line(run, None)
    if clean:
        lines.append(clean)
    return head + lines


def _fanout_activity(step: dict) -> str:
    """Which on-demand split applies to this step, or empty when none does.

    scope.baseline is the sealed-goal predicate, so root-cause assess is not
    printed for it. route.s4 assesses like review.report does (2026-12-30):
    the analyze step of debug-repro enters the loop assess → wave → merge →
    reconcile → assess… until assess itself says the ledger is closed —
    the round protocol lives in agents.md「轮循环协议」.
    """
    kind = step.get("kind")
    if kind == "deliver.code_pass":
        return "code"
    if kind == "review.fix":
        return "fix"
    if kind == "verify.plan":
        return "plan"
    if kind == "verify.run":
        mode = (step.get("with") or {}).get("mode")
        return "selftest" if mode == "selftest" else "run"
    if kind == "route.s4":
        # Same fence shape as review.report: a step pinned to anything
        # besides the ledger and the shard dir cannot also grow shards, so
        # it stays a fence — the product's opt-out of the wave.
        writes = [str(w) for w in (step.get("writes") or []) if str(w).strip()]
        if any(item != "hypotheses.yaml" and not item.startswith("verify/shards/")
               for item in writes):
            return ""
        return "rootcause"
    if kind == "review.report":
        # A step whose write set is one review.md (optionally plus the
        # shards directory it may fan out into) can be assessed; anything
        # else pinned in writes cannot also grow review/shards/. Products
        # that want the fan keep this exact two-entry form (or no writes at
        # all, like code-review) — a bare ["review.md"] stays a fence.
        writes = [str(w) for w in (step.get("writes") or []) if str(w).strip()]
        if any(item != "review.md" and not item.startswith("review/shards/")
               for item in writes):
            return ""
        return "report"
    return ""



def fanout_manifest(run_path: Path, activity: str, repo: Path | None) -> Path:
    """Review and root-cause manifests sit with the other intermediate files."""
    legacy = ticket_of(run_path) / "verify" / f"fanout-{activity}.yaml"
    if activity not in doc_home.PROCESS_ACTIVITIES or repo is None:
        return legacy
    data = safeyaml.mapping(run_path) or {}
    feature = str(data.get("feature") or "")
    if not feature or feature == "-":
        return legacy
    work = doc_home.homes(repo, feature)["work"] / "verify" / f"fanout-{activity}.yaml"
    if work.is_file() or not legacy.is_file():
        return work
    return legacy


def fanout_shard_ids(run_path: Path, step: dict, repo: Path | None = None) -> list[str] | None:
    """Shard ids when this step's manifest says FANOUT. None when it does not."""
    activity = _fanout_activity(step)
    if not activity:
        return None
    path = fanout_manifest(run_path, activity, repo)
    data = safeyaml.mapping(path) if path.is_file() else None
    if not data or data.get("decision") != "FANOUT":
        return None
    return [str(item.get("id")) for item in (data.get("shards") or []) if isinstance(item, dict) and item.get("id")]


def step_snapshot(step: dict) -> dict:
    """Recipe fields copied onto the run. Runtime keys (status, signoff) stay off."""
    keys = ("id", "kind", "label", "with", "group", "writes", "react", "tool", "slots", "branch")
    return {key: step[key] for key in keys if key in step}


def _hop_budget(data: dict, step: dict) -> tuple[int, int]:
    """Used hops and the cap, taken from the loop file. The step is only a fallback."""
    hops = data.get("hops")
    used = len(hops) if isinstance(hops, list) else 0
    cap = data.get("max_hops")
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
        raw = step.get("react")
        cap = raw.get("max_hops", 8) if isinstance(raw, dict) else 8
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
        cap = 8
    return used, cap


def _loop_line(run: dict, step: dict) -> str:
    if not isinstance(step.get("react"), dict):
        return ""
    feature = str(run.get("feature") or "")
    sid = str(step.get("id") or "")
    if not feature or feature == "-" or not sid:
        return ""
    path = sink_dir("react") / ("%s--%s.yaml" % (feature, sid))
    if not path.is_file():
        return "LOOP absent"
    data = safeyaml.mapping(path) or {}
    used, cap = _hop_budget(data, step)
    return "LOOP %s hops=%d/%d" % (data.get("status") or "absent", used, cap)


def _tool_line(step: dict) -> str:
    if step.get("kind") != "tool.step":
        return ""
    command = workflow_compose.tool_command(str(step.get("tool") or ""))
    return "TOOL %s" % (command or step.get("tool") or "")


def _tool_lines(step: dict) -> list[str]:
    line = _tool_line(step)
    if not line:
        return []
    tool_id = str(step.get("tool") or "")
    inputs, outputs = workflow_compose.tool_contract(tool_id)
    lines = [line]
    limit = workflow_compose.tool_limit(tool_id)
    if limit:
        lines.append("LIMIT " + limit)
    if inputs:
        lines.append("IN " + ",".join(inputs))
    if outputs:
        lines.append("OUT " + ",".join(outputs))
    return lines


def _react_line(step: dict, feature: str = "") -> str:
    return "\n".join(_react_lines(step, feature))


def _react_lines(step: dict, feature: str) -> list[str]:
    raw = step.get("react")
    if not isinstance(raw, dict) or not raw.get("candidates"):
        return []
    names = [str(name) for name in raw["candidates"]]
    hops = raw.get("max_hops", 8)
    exit_to = raw.get("on_exhaust", "human")
    fail_to = raw.get("on_fail", "human")
    head = "REACT candidates=%s max_hops=%s on_exhaust=%s on_fail=%s" % (",".join(names), hops, exit_to, fail_to)
    sid = str(step.get("id") or "")
    if not feature or feature == "-" or not sid:
        return [head]
    return [head, *_react_script(feature, sid, names, hops, exit_to, fail_to)]


def _react_script(feature: str, sid: str, names: list[str], hops: object, exit_to: str, fail_to: str) -> list[str]:
    flags = " ".join("--candidate %s" % name for name in names)
    base = "python3 scripts/react_loop.py"
    where = "--feature %s --step %s" % (feature, sid)
    log = sink_dir("react") / ("%s--%s.yaml" % (feature, sid))
    return [
        "REACT_LOG %s" % log,
        "REACT_OPEN %s open %s %s --max-hops %s --on-exhaust %s --on-fail %s" % (base, where, flags, hops, exit_to, fail_to),
        "REACT_ACT %s act %s --thought TEXT --action ID" % (base, where),
        "REACT_OBSERVE %s observe %s --text TEXT" % (base, where),
        "REACT_FINISH %s finish %s" % (base, where),
        "REACT_SHOW %s show %s" % (base, where),
    ]


def _asked_names(step: dict) -> list[str]:
    names = [str(name) for name in (step.get("slots") or [])]
    if step.get("kind") != "tool.step":
        return names
    inputs, _outputs = workflow_compose.tool_contract(str(step.get("tool") or ""))
    for name in inputs:
        if name not in names:
            names.append(name)
    return names


def _missing_slots(run: dict, step: dict) -> list[str]:
    params = run.get("params") or {}
    missing = []
    for name in _asked_names(step):
        value = params.get(name)
        if value is None or (isinstance(value, str) and not str(value).strip()):
            missing.append(name)
    return missing


def _ask_lines(step: dict, missing: list[str]) -> list[str]:
    lines = [
        f"NEXT {step['id']}  kind={step['kind']}  status={step.get('status', 'pending')}",
        f"OPEN {KINDS.get(step['kind'], '-')}",
        "ASK slot " + ",".join(missing),
    ]
    if _drive_is_auto():
        lines.append(
            "DRIVE_HINT uniquely known slots autofill on next; else "
            "workflow.py param <name>=<value> (do not ask to confirm the fill)"
        )
    return lines


def _take_branch(run: dict, step: dict, status: str) -> str:
    branch = step.get("branch") if isinstance(step.get("branch"), dict) else {}
    key = "pass" if status == "PASS" else "fail" if status == "FAIL" else ""
    target = str(branch.get(key) or "")
    if not target:
        return ""
    ids = [item.get("id") for item in run.get("steps") or []]
    here = ids.index(step.get("id"))
    if target not in ids or ids.index(target) <= here:
        raise Blocked(f"{step.get('id')} branch {key} {target} is not a later step")
    dest = ids.index(target)
    if _settled(run["steps"][dest]):
        raise Blocked("%s branch %s %s is already settled" % (step.get("id"), key, target))
    _skip_between(run, here, dest, str(step.get("id") or ""), target)
    if status == "FAIL":
        step["branch_to"] = target
    return target


def _skip_between(run: dict, here: int, dest: int, source: str, target: str) -> None:
    for item in run["steps"][here + 1:dest]:
        if _settled(item):
            continue
        item["status"] = "SKIPPED"
        item["note"] = "branch %s -> %s" % (source, target)


def _step_lines(run: dict, step: dict) -> list[str]:
    missing = _missing_slots(run, step)
    if missing:
        return _ask_lines(step, missing)
    kind = step["kind"]
    lines = [
        f"NEXT {step['id']}  kind={kind}  status={step.get('status', 'pending')}",
        f"OPEN {KINDS.get(kind, '-')}",
        kind_agents.delegate_line(kind),
    ]
    activity = _fanout_activity(step)
    if activity:
        feature = str(run.get("feature") or "-")
        lines.append(
            "FANOUT_ASSESS "
            f"{activity} python3 scripts/fanout.py assess --feature {feature} --activity {activity}"
        )
    if step.get("label"):
        lines.append(f"LABEL {step['label']}")
    if step.get("group"):
        lines.append(f"GROUP {step['group']}")
    if step.get("writes"):
        lines.append("WRITES " + ", ".join(step["writes"]))
    react_line = _react_line(step, str(run.get("feature") or ""))
    if react_line:
        lines.append(react_line)
    loop_line = _loop_line(run, step)
    if loop_line:
        lines.append(loop_line)
    lines.extend(_tool_lines(step))
    if step.get("with"):
        lines.append(f"WITH {step['with']}")
    key = workflow_defaults.KIND_COMMANDS.get(kind)
    if key:
        lines.append(f"COMMAND workflow-defaults.yaml {key}")
    if kind == "human.gate":
        if is_decision_gate(step):
            lines.append("DECISION a person chooses; do not record this step until they answer")
            lines.append(f"Will write: {will_write_line(step)}")
        else:
            tiers = auto_tiers(step)
            check = auto_check(step)
            if tiers and check:
                if _solo_e2e():
                    # One person, every role, drive=auto: a P0 tier rides the
                    # same machine checks instead of stopping mid-chain.
                    tiers = tuple(sorted(set(tiers) | {"P0"}))
                if _drive_is_auto():
                    gate_tail = (
                        "a FAIL or another tier means stop; a SIGNAL under drive=auto means "
                        "write recommend then decide --all-open --source auto (hard holds still ask)"
                    )
                else:
                    gate_tail = "a FAIL, a SIGNAL or another tier means stop and ask"
                lines.append(
                    f"GATE at {'/'.join(sorted(tiers))}: record AUTO runs check-feature {check.stage} "
                    f"and keeps its output in {check.log}; {gate_tail}"
                )
                lines.append(f"Will write: {will_write_line(step)}")
            else:
                lines.append(f"GATE pass. Will write: {will_write_line(step)}")
            lines.append("GATE do not ask for a confirmation")
    feature = str(run.get("feature") or "-")
    if force_leases() and feature != "-" and kind_agents.KIND_AGENTS.get(kind, "-") != "-":
        lines.append(
            f"STEP workflow.py step {step['id']} --feature {feature} hands it over and prints the brief; "
            f"workflow.py land {step['id']} --feature {feature} --report - takes each report"
        )
    purpose = lease_purpose(run, step)
    if purpose == "write":
        lines.append(f"LEASE workflow.py delegate {step['id']} before the agent starts; it writes only arch.yaml includes")
    elif purpose == "verify":
        lines.append(f"LEASE workflow.py delegate {step['id']} before the verifier starts; it writes only inside the ticket")
    verifier = kind_agents.KIND_VERIFIER.get(kind)
    if verifier:
        if force_leases():
            lines.append(
                f"VERIFY workflow.py delegate {step['id']} --verify once the writer returns; "
                f"{verifier} records its report with role: verifier"
            )
        lines.append(f"VERIFY {verifier} confirms before PASS: --verified-by {verifier} --verify-evidence <report>")
    return lines


def write_report(run_path: Path, run: dict) -> Path:
    report = run_path.with_name("report.md") if run_path.name == "run.yaml" else run_path.with_suffix(".md")
    rows = [f"# {run['workflow_id']} · {run['feature']} · {run['status']}", "", "| step | kind | status | evidence |", "|---|---|---|---|"]
    for step in run["steps"]:
        rows.append(f"| {step['id']} | {step['kind']} | {step.get('status', 'pending')} | {step.get('evidence', '')} |")
    if run.get("revisions"):
        rows += ["", "## revisions", ""]
        rows += [f"- {r['at']} {r.get('step', '')} {r['note']}" for r in run["revisions"]]
    report.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(report, "\n".join(rows) + "\n")
    return report


def cmd_resolve(args: argparse.Namespace) -> int:
    print(resolve(args.workflow, session_repo(args.repo)))
    return 0


def cmd_start(args: argparse.Namespace) -> int:
    repo = session_repo(args.repo)
    recipe_path = resolve(args.workflow, repo)
    recipe = load_yaml(recipe_path)
    errors: list[str] = []
    check_recipe(recipe, recipe_path, errors)
    steps = []
    if isinstance(recipe, dict):
        steps, compose_errors = workflow_compose.composed_steps(recipe, workflow_compose.recipes_under(recipe_path))
        errors.extend(compose_errors)
    if errors:
        for err in errors:
            print("FAIL " + err, file=sys.stderr)
        return 1
    given = {}
    for item in args.param or []:
        if "=" not in item:
            raise SystemExit(f"--param wants k=v, got {item!r}")
        key, value = item.split("=", 1)
        given[key.strip()] = value
    feature = args.feature or str(given.get("feature") or "")
    needs_ticket = recipe.get("needs_ticket") is not False
    deliver = None
    if feature:
        if repo is None:
            raise Blocked("a ticket run needs a product checkout; cd into it or pass --repo")
        if any(p["name"] == "feature" for p in recipe.get("params") or []):
            given.setdefault("feature", feature)
        deliver = doc_home.homes(repo, feature)["deliver"]
    if needs_ticket:
        if not feature:
            raise Blocked(f"{recipe['id']} needs a ticket: pass --feature")
        if deliver is None or not deliver.is_file():
            raise Blocked(f"missing {deliver}")
    params = bind_params(recipe, given, repo, deliver)
    if repo is not None:
        code, lines = workflow_defaults.check_recipe(repo, recipe_path)
        if code:
            raise Blocked("; ".join(lines))
    run_path = run_path_for(recipe, feature, repo)
    run = {
        "schema_version": 1,
        # Read by the Go side on every record: lease acquire keys the
        # single-writer slot by run_id, and the audit chain links step
        # events to it. The file stays the driver (E2.1 option B,
        # 2026-11-22); this id is how SQLite rows tie back to the file.
        "run_id": ids.ulid(),
        "workflow_id": recipe["id"],
        "recipe": str(recipe_path),
        "feature": feature or "-",
        "status": "running",
        "started_at": now(),
        "params": params,
        "policy": recipe.get("policy") or {},
        "steps": [step_snapshot(step) for step in steps],
        "revisions": [],
        "recipe_digest": recipe_digest(recipe_path),
        "feedback": {"status": "pending"},
    }
    stamp_open_group(run, ticket_of(run_path))
    claim_run(run_path, run)
    write_report(run_path, run)
    if _drive_is_auto() and repo is not None:
        try:
            import staffing as staff_mod  # noqa: WPS433

            _staff, written = staff_mod.auto_solo_under_drive(
                repo, git_name=staff_mod.git_user(),
            )
            if written is not None:
                print("DRIVE_AUTO staffing=solo %s" % written)
        except Exception:
            pass
        if feature:
            _settle_ticket_under_drive(run, args)
        if slots_to_autofill(run):
            filled: list[str] = []

            def mutate(data: dict) -> dict:
                filled[:] = try_autofill_slots(data)
                return data

            run = save_run(run_path, mutate)
            if filled:
                print("DRIVE_AUTO slots=%s" % ",".join(filled))
    print(f"RUN {run_path}")
    print("\n".join(next_line(run)))
    return 0


def cmd_param(args: argparse.Namespace) -> int:
    if "=" not in args.item:
        raise SystemExit("param wants k=v, got %r" % args.item)
    key, value = args.item.split("=", 1)
    key, value = key.strip(), value.strip()
    if not key or not value:
        raise Blocked("param wants a name and a non-empty value")
    path = find_run(args)
    done: dict = {}

    def mutate(run: dict) -> dict:
        _set_slot(run, key, value)
        done["run"] = run
        return run

    save_run(path, mutate)
    write_report(path, done["run"])
    print("PARAM %s" % key)
    print("\n".join(next_line(done["run"])))
    return 0


def _set_slot(run: dict, key: str, value: str) -> None:
    if run.get("status") in ("done", "aborted"):
        raise Blocked("run is %s" % run.get("status"))
    allowed = []
    for step in open_steps(run):
        for name in _asked_names(step):
            if name not in allowed:
                allowed.append(name)
    if key not in allowed:
        raise Blocked("%s is not a slot on the open step" % key)
    params = run.setdefault("params", {})
    if not isinstance(params, dict):
        raise Blocked("params is not a mapping")
    params[key] = value
    run.setdefault("revisions", []).append({"at": now(), "note": "param %s" % key})




def _drive_is_auto() -> bool:
    try:
        import drive_mode  # noqa: WPS433

        mode, _source = drive_mode.current()
        return mode == "auto"
    except Exception:
        return False


def _feedback_signer() -> str:
    try:
        import staffing as staff_mod  # noqa: WPS433

        name = str(staff_mod.git_user() or "").strip()
    except Exception:
        name = ""
    if name and is_human(name):
        return name
    return ""


def _auto_agent_feedback(path: Path, feature: str, done: list) -> bool:
    """Under drive=auto, write status:none once and clear the stop.

    Does not overwrite a file that already has tags (person started filling).
    """
    if not _drive_is_auto():
        return False
    if path.is_file():
        doc = safeyaml.mapping(path) or {}
        status = str(doc.get("status") or "").strip().lower()
        if status in ("received", "none"):
            return True
        tags = doc.get("tags") or []
        if isinstance(tags, list) and any(str(t).strip() for t in tags):
            return False
    payload = {
        "schema_version": 1,
        "feature": feature if feature and feature != "-" else "",
        "status": "none",
        "tags": [],
        "by": _feedback_signer(),
        "note": "auto:drive-mode; round feedback deferred (%s)" % ",".join(str(x) for x in done),
    }
    wrote = {"ok": False}

    def mutate(data: dict) -> dict:
        status = str(data.get("status") or "").strip().lower()
        if status in ("received", "none"):
            return data
        tags = data.get("tags") or []
        if isinstance(tags, list) and any(str(t).strip() for t in tags):
            return data
        wrote["ok"] = True
        return dict(payload)

    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        safeyaml.save_locked(path, mutate)
    except Exception:
        path.write_text(safeyaml.dump(payload), encoding="utf-8")
        wrote["ok"] = True
    if not wrote["ok"]:
        return True
    print(f"DRIVE_AUTO agent-feedback=none {path}")
    return True


def agent_feedback_block(run: dict, run_path: Path) -> str | None:
    """Hard stop once per round when every delegated step has a terminal status.

    Contract:整轮一次. Missing or pending agent-feedback.yaml blocks next.
    status received|none clears the stop. Env IDEV_AGENT_FEEDBACK=off is the
    break-glass for golden/selfcheck (not for product runs). drive_mode=auto
    writes status:none once and continues (unless tags were already filled).
    """
    flag = (os.environ.get("IDEV_AGENT_FEEDBACK") or "").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return None
    steps = run.get("steps") or []
    done, open_ = [], []
    for step in steps:
        if not step.get("delegated"):
            continue
        st = str(step.get("status") or "pending").upper()
        if st in STEP_STATUS and st != "PENDING":
            # STEP_STATUS may not include pending — treat unknown as open
            if st in ("PASS", "FAIL", "BLOCKED", "UNPROVEN", "SKIPPED", "AUTO"):
                done.append(step.get("id"))
            else:
                open_.append(step.get("id"))
        else:
            open_.append(step.get("id"))
    if not done or open_:
        return None
    path = Path(run_path).resolve().parent / "agent-feedback.yaml"
    if not path.is_file():
        if _auto_agent_feedback(path, str(run.get("feature") or ""), done):
            return None
        return (
            f"STOP agent-feedback: round of delegations finished ({', '.join(done)}); "
            f"write {path} once (status: received|none + tags/by/note). "
            f"See references/agent-feedback.example.yaml"
        )
    doc = safeyaml.mapping(path) or {}
    status = str(doc.get("status") or "").strip().lower()
    if status in ("received", "none"):
        return None
    if _auto_agent_feedback(path, str(run.get("feature") or ""), done):
        return None
    return (
        f"STOP agent-feedback: {path} status={status or 'pending'}; "
        "set status: received (with tags/by/note) or status: none"
    )


def slots_to_autofill(run: dict) -> dict[str, str]:
    """Slot name → value the run already knows uniquely. Does not mutate."""
    if not _drive_is_auto():
        return {}
    params = run.get("params") if isinstance(run.get("params"), dict) else {}
    feature = str(run.get("feature") or "").strip()
    workflow_id = str(run.get("workflow_id") or "").strip()
    product = ""
    repo = None
    try:
        from product_marker import load_marker  # noqa: WPS433
        from product_sink import product_repo  # noqa: WPS433

        repo = product_repo()
        if repo is not None:
            product = str((load_marker(repo) or {}).get("id") or "").strip()
    except Exception:
        product = ""
        repo = None
    found: dict[str, str] = {}
    for step in open_steps(run):
        for name in _asked_names(step):
            cur = params.get(name)
            if cur is not None and str(cur).strip():
                continue
            if name in found:
                continue
            if name == "feature" and feature and feature != "-":
                found[name] = feature
            elif name == "product" and product:
                found[name] = product
            elif name == "repo" and repo is not None:
                found[name] = str(repo)
            elif name in ("workflow", "workflow_id") and workflow_id:
                found[name] = workflow_id
            elif name == "scope":
                with_scope = str((step.get("with") or {}).get("scope") or "").strip()
                if with_scope:
                    found[name] = with_scope
    return found


def try_autofill_slots(run: dict) -> list[str]:
    """Under drive=auto, fill slots that the run already knows uniquely."""
    found = slots_to_autofill(run)
    if not found:
        return []
    params = run.setdefault("params", {})
    if not isinstance(params, dict):
        return []
    for name, value in found.items():
        params[name] = value
    run.setdefault("revisions", []).append({
        "at": now(),
        "note": "auto:drive-mode slots %s" % ",".join(found),
    })
    return list(found)


def _signal_hint_lines(run: dict, path: Path) -> list[str]:
    """Under drive=auto, surface open signals with a ready decide --all-open skeleton."""
    if not _drive_is_auto():
        return []
    feature = str(run.get("feature") or "")
    lines: list[str] = []
    try:
        import drive_mode  # noqa: WPS433
    except Exception:
        drive_mode = None
    for step in open_steps(run):
        sid = str(step.get("id") or "")
        if not sid:
            continue
        asked = unanswered(path, sid)
        if not asked:
            continue
        lines.append("SIGNALS open=%s step=%s" % ("; ".join(asked), sid))
        if all(hard_held_signal(s) for s in asked):
            lines.append(
                "DRIVE_HINT remaining signals are hard holds; "
                "ask the person (never auto-decide)"
            )
        elif drive_mode is not None:
            lines.append("DRIVE_HINT %s" % drive_mode.decide_hint(sid, feature))
        else:
            hint = f"workflow.py decide {sid} --all-open --source auto --recommend <档>"
            if feature and feature != "-":
                hint += f" --feature {feature}"
            lines.append("DRIVE_HINT %s" % hint)
    return lines


def _settle_ticket_under_drive(run: dict, args: argparse.Namespace) -> None:
    """Under drive=auto, settle verify feedback + scope_debt for this ticket."""
    if not _drive_is_auto():
        return
    feature = str(run.get("feature") or getattr(args, "feature", "") or "").strip()
    if not feature or feature == "-":
        return
    repo = session_repo(str(getattr(args, "repo", "") or ""))
    if repo is None:
        return
    try:
        import drive_mode  # noqa: WPS433
    except Exception:
        return
    try:
        fb = drive_mode.settle_verify_feedback(repo, feature)
        if fb is not None:
            print("DRIVE_AUTO verify-feedback=none %s" % fb)
    except Exception:
        pass
    try:
        debt = drive_mode.settle_scope_debt(repo, feature)
        if debt is not None:
            print("DRIVE_AUTO scope-debt %s" % debt)
    except Exception:
        pass


def _settle_open_signals_under_drive(run: dict, path: Path) -> int:
    """Under drive=auto, adopt stamped RECOMMEND or [承重]+PASS default.

    Walks every step (not only open ones): a settled step can still leave
    unanswered signals that later gates refuse.
    """
    if not _drive_is_auto():
        return 0
    try:
        import drive_mode  # noqa: WPS433
    except Exception:
        return 0
    total = 0
    for step in run.get("steps") or []:
        if not isinstance(step, dict):
            continue
        sid = str(step.get("id") or "")
        if not sid:
            continue
        asked = unanswered(path, sid)
        if not asked:
            continue
        record = latest_delegation(path, sid) or {}
        raw = report_text(record)
        structured = str(((record.get("report") or {}).get("status") or "")).strip()
        stamped, quote = drive_mode.resolve_signal_recommend(
            raw, asked, status=structured,
        )
        if not stamped:
            continue
        decided = _auto_decide_open_signals(path, sid, asked, stamped, quote=quote)
        if decided:
            print("DRIVE_AUTO decided=%d step=%s recommend=%s" % (decided, sid, stamped))
            total += decided
    return total


def _auto_decide_open_signals(
    path: Path,
    step_id: str,
    signals: list[str],
    recommend: str,
    quote: str = "auto:recommend",
) -> int:
    """Adopt recommend for open signals that are not irreversible holds.

    Skips hard-held signals one by one so a mixed batch can still settle
    safe [承重] assumptions.
    """
    if not signals or not recommend:
        return 0
    tag = str(quote or "").strip() or "auto:recommend"
    count = 0
    for signal in signals:
        text = str(signal or "").strip()
        if not text:
            continue
        if hard_held_signal(text):
            continue
        append_decision(path, step_id, {
            "signal": text,
            "question": "auto:" + text,
            "answer": recommend,
            "quote": tag,
            "options": "",
            "recommend": recommend,
            "source": "auto",
        })
        count += 1
    return count


def hard_held_signal(signal: str, relax_solo: bool = False) -> bool:
    try:
        import drive_mode  # noqa: WPS433

        return drive_mode.hard_held_signal(signal, relax_solo=relax_solo)
    except Exception:
        return False


def hard_held_signals(signals: list[str]) -> bool:
    try:
        import drive_mode  # noqa: WPS433

        return drive_mode.hard_held_signals(signals)
    except Exception:
        return False


def cmd_next(args: argparse.Namespace) -> int:
    path = find_run(args)
    run = load_yaml(path)
    block = agent_feedback_block(run, path)
    if block:
        print(block, file=sys.stderr)
        raise Blocked(block)
    _refuse_undigested_stage_hop(run, path)
    _settle_ticket_under_drive(run, args)
    _settle_open_signals_under_drive(run, path)
    if slots_to_autofill(run):
        filled: list[str] = []

        def mutate(data: dict) -> dict:
            filled[:] = try_autofill_slots(data)
            return data

        run = save_run(path, mutate)
        if filled:
            print("DRIVE_AUTO slots=%s" % ",".join(filled))
    print("\n".join(next_line(run)))
    for line in _signal_hint_lines(run, path):
        print(line)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    path = find_run(args)
    run = load_yaml(path)
    print(f"RUN {path}  {run['workflow_id']}  {run['status']}")
    for step in run["steps"]:
        print(f"  {step.get('status', 'pending'):9} {step['id']}  {step['kind']}")
    return 0


def prompts_log_path() -> Path:
    """Same file hooks/prompt_log.py appends to (IDEV_DATA/prompts.log)."""
    raw = (os.environ.get("IDEV_DATA") or "").strip()
    root = Path(raw).expanduser().resolve() if raw else (Path.home() / ".idev").resolve()
    return root / "prompts.log"


def quote_in_prompts_log(quote: str) -> bool:
    """True when the exact quote appears as a line or substring in a logged prompt."""
    path = prompts_log_path()
    if not path.is_file():
        return False
    needle = quote.strip()
    if not needle:
        return False
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            if needle in line:
                return True
            continue
        text = str((row or {}).get("text") or "")
        if needle == text.strip() or needle in text:
            return True
    return False


def prompts_log_active_for_cwd() -> bool:
    """True when prompts.log has a recent entry whose cwd matches this process.

    Used to auto-enable quote checking without forcing every golden/selfcheck
    to export IDEV_PROMPT_LOG_CHECK=1 (those runs use an empty or foreign log).
    """
    path = prompts_log_path()
    if not path.is_file():
        return False
    cwd = str(Path.cwd().resolve())
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    for line in reversed(lines[-50:]):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        logged = str((row or {}).get("cwd") or "").strip()
        if not logged:
            continue
        try:
            logged_res = str(Path(logged).expanduser().resolve())
        except OSError:
            logged_res = logged
        if logged_res == cwd or cwd.startswith(logged_res + os.sep) or logged_res.startswith(cwd + os.sep):
            return True
    return False


def prompt_log_check_enabled() -> bool:
    """Force-on via env, or auto-on when this cwd already has logged prompts."""
    flag = (os.environ.get("IDEV_PROMPT_LOG_CHECK") or "").strip().lower()
    if flag in ("1", "true", "yes"):
        return True
    if flag in ("0", "false", "no", "off"):
        return False
    return prompts_log_active_for_cwd()


def chat_signoff(by: str, quote: str, gate_type: str = "", origin: str = "") -> dict:
    """Record who passed the step. The quote is a note, not a grammar.

    An explicit --by that names an agent is refused. A blank --by is the check
    itself. gate_type and origin are unused; they stay so callers do not change.
    """
    _ = gate_type, origin
    if not people_whitelist():
        raise Blocked(
            "human.gate PASS needs a people.yaml whitelist; "
            "blacklist-only is not enough"
        )
    name = (by or "").strip()
    if name:
        refusal = signoff_by_refusal(name)
        if refusal:
            raise Blocked(refusal)
    text = (quote or "").strip()
    return {
        "by": name,
        "quote": text,
        "at": now(),
        "assurance": "chat" if text else "auto",
    }


def cmd_record(args: argparse.Namespace) -> int:
    path = find_run(args)
    status = args.status.upper()
    if status not in STEP_STATUS:
        raise SystemExit(f"status must be one of {sorted(STEP_STATUS)}")

    # The yaml lock only covers the read-modify-write. idev is a subprocess
    # and must not run while that lock is held, or every other writer of this
    # run waits on the database. The facts those calls return are applied
    # under the lock only if the step is still the one they were read from.
    done: dict = {}
    pre: dict = {}

    def peek(run: dict) -> None:
        if not run or "steps" not in run or run.get("status") not in ("running", "blocked"):
            return
        step = next((s for s in run["steps"] if s["id"] == args.step), None)
        if step is None:
            return
        held = step.get("lease") or {}
        purpose = lease_purpose(run, step) if status == "PASS" else None
        shard_ids = fanout_shard_ids(path, step, session_repo(args.repo)) or []
        shard_maps = step.get("shard_leases") or {}
        shard_lease_ids = sorted(
            str((shard_maps.get(sid) or {}).get("id") or "") for sid in shard_ids
        )
        writes = [str(w) for w in (step.get("writes") or []) if str(w).strip()]
        has_report, has_line, write_changed = (False, False, [])
        if writes:
            has_report, has_line, write_changed = delegation_changed(path, step["id"])
        disk_outside = disk_outside_group(run, step, ticket_of(path)) if writes else []
        pre.update(
            seen=True,
            kind=step["kind"],
            gate_id=str((step.get("gate") or {}).get("id") or ""),
            lease_id=str(held.get("id") or ""),
            shard_ids=shard_ids,
            shard_lease_ids=shard_lease_ids,
            purpose=purpose,
            changed=changed_paths(path, step["id"]) if purpose else [],
            writes=writes,
            has_report=has_report,
            has_changed=has_line,
            write_changed=write_changed,
            disk_outside=disk_outside,
            group_writes=group_writes(run, step) if writes else [],
            verifier=kind_agents.KIND_VERIFIER.get(step["kind"]),
            feature=str(run.get("feature") or ""),
            verify_lease_id=str((step.get("verify_lease") or {}).get("id") or ""),
            verify_lease_agent=str((step.get("verify_lease") or {}).get("agent") or ""),
            gate_type=gate_type(step) if step.get("kind") == "human.gate" else "",
            origin=str((step.get("with") or {}).get("origin") or ""),
        )
        if (status == "AUTO" and step["kind"] == "human.gate"
                and (_step_open(run, step) or args.note)
                and risk_tier_of(run, path) in auto_tiers(step)
                and not (args.by or args.quote)):
            pre["auto"] = auto_check(step)

    safeyaml.load_locked(path, peek)
    verifier_pre = pre.get("verifier")
    flags_missing = bool(
        verifier_pre and status == "PASS"
        and (args.verified_by != verifier_pre or not args.verify_evidence)
    )
    signed = None
    if (pre.get("seen") and not flags_missing and pre.get("kind") == "human.gate"
            and status == "PASS" and go_engine() and pre.get("gate_id")):
        agreed = chat_signoff(
            args.by or "", args.quote or "", str(pre.get("gate_type") or ""), str(pre.get("origin") or "")
        )
        settle_open_gate(str(pre["gate_id"]), agreed["quote"])
        signed = signed_answer({"id": args.step, "gate": {"id": pre["gate_id"]}})
    check = pre.get("auto")
    if check and args.evidence in ("", check.log):
        # `current` resolves to the ticket's stage before the check runs, and
        # the lock-side validation below compares against the same resolution.
        check = _resolved_auto_check(check, path)
        pre["auto_run"] = run_auto_check(path, pre["feature"], check, session_repo(args.repo))
        pre["auto"] = check
    if (pre.get("seen") and not flags_missing and pre.get("purpose")
            and pre.get("lease_id") and pre.get("changed")):
        outside = idev(
            "lease", "check", pre["lease_id"],
            *[a for p in pre["changed"] for a in ("--path", p)],
        ).get("outside") or []
        if outside:
            _refuse_outside_lease(str(pre["purpose"]), outside, args.step)
    if pre.get("writes"):
        blocked = writes_block(
            args.step,
            pre["writes"],
            bool(pre.get("has_report")),
            bool(pre.get("has_changed")),
            list(pre.get("write_changed") or []),
        )
        if blocked:
            raise Blocked(blocked)
        outside_disk = list(pre.get("disk_outside") or [])
        if outside_disk:
            allowed = ", ".join(pre.get("group_writes") or [])
            raise Blocked(
                f"{args.step} disk changed files outside the group writes ({allowed}): "
                + ", ".join(outside_disk)
                + " — revert them; this wave writes only those paths"
            )
    reason = (args.accept_with_findings or "").strip()
    if reason and status != "PASS":
        raise Blocked("--accept-with-findings goes with PASS")
    if (pre.get("seen") and status == "PASS"
            and kind_agents.KIND_AGENTS.get(str(pre.get("kind")), "-") != "-"):
        findings, accepted = delegation_findings(path, args.step, session_repo(args.repo))
        if findings and not reason:
            raise Blocked(
                f"{args.step}'s delegation fails machine checks: {', '.join(findings)} — "
                f"send it back (delegation.py check --feature {pre['feature']} --step {args.step} shows why), "
                "or record PASS --accept-with-findings \"<why it passes anyway>\""
            )
        if reason and not findings:
            raise Blocked(
                f"{args.step}'s latest delegation fails no machine check; drop --accept-with-findings"
            )
        if findings:
            accept_findings(accepted, findings, reason)
            pre["accepted_findings"] = {
                "checks": findings,
                "reason": reason,
                "attempt": safeyaml.as_int((accepted or {}).get("attempt"), 1),
            }

    def mutate(run: dict) -> dict:
        if not run or "steps" not in run:
            raise Blocked(f"{path} is empty or unreadable; not overwriting it")
        if run["status"] not in ("running", "blocked"):
            raise Blocked(f"run is {run['status']}; start a new one")
        steps = {s["id"]: s for s in run["steps"]}
        step = steps.get(args.step)
        if step is None:
            raise Blocked(f"no step {args.step} in this run")
        if not _step_open(run, step):
            if "status" not in step:
                cur = current_step(run)
                who = cur["id"] if cur else "the open steps"
                raise Blocked(f"finish {who} first; record it SKIPPED to skip")
            if not args.note:
                raise Blocked(f"{step['id']} is already {step['status']}; changing it needs --note")
        human_gate = step["kind"] == "human.gate"
        if human_gate and status == "PASS" and go_engine() and str((step.get("gate") or {}).get("id") or ""):
            gid = str((step.get("gate") or {}).get("id") or "")
            if signed is None or gid != str(pre.get("gate_id") or ""):
                raise Blocked(f"{step['id']} changed while it was being recorded; record again")
            blocked_signer = staffing.signer_refusal(
                session_repo(args.repo), signed["by"], gate_type(step), deliver_stage(path)
            )
            if blocked_signer:
                raise Blocked(blocked_signer)
            step["signoff"] = signed
        elif human_gate and status == "PASS":
            payload = step.get("with") or {}
            signoff = chat_signoff(
                args.by or "", args.quote or "", gate_type(step), str(payload.get("origin") or "")
            )
            blocked_signer = staffing.signer_refusal(
                session_repo(args.repo), signoff["by"], gate_type(step), deliver_stage(path)
            )
            if blocked_signer and signoff["by"]:
                raise Blocked(blocked_signer)
            step["signoff"] = signoff
        elif human_gate and status == "SKIPPED" and not args.evidence:
            raise Blocked(
                "a gate is skipped only with --evidence: the earlier signoff, "
                "or the file that shows nothing is left to sign"
            )
        elif human_gate and status == "AUTO":
            tier = risk_tier_of(run, path)
            tiers = auto_tiers(step)
            if tier not in tiers:
                # solo_e2e (one person, every role, drive=auto): the person
                # said stage confirmations are not stops, so a P0 tier passes
                # the same machine checks — 0 FAIL, no SIGNAL, no unanswered
                # signal — instead of asking mid-chain. The FINAL_REVIEW
                # after done still shows the person everything.
                if not (tier == "P0" and _solo_e2e_for(args)):
                    raise Blocked(
                        f"{step['id']} may not pass on machine checks at {tier}; "
                        "it needs a person's signoff"
                    )
            if args.by or args.quote:
                raise Blocked("AUTO is not a signoff; drop --by / --quote")
            # pre["auto"] carries the peek-side resolution (a `current` stage
            # already resolved to the ticket's stage); auto_check(step) alone
            # would rebuild the unresolved recipe value and never match.
            check = pre.get("auto") or auto_check(step)
            if check is None:
                raise Blocked(
                    f"{step['id']} is a {gate_type(step)} gate; no machine check can pass it "
                    "(with.auto_stage names one), so it needs a person's signoff"
                )
            if args.evidence and args.evidence != check.log:
                raise Blocked(
                    f"AUTO keeps the output of the check it runs in {check.log}; "
                    "drop --evidence or name that file"
                )
            ran = pre.get("auto_run")
            if not ran or ran["log"] != check.log:
                raise Blocked(f"{step['id']} changed while it was being recorded; record again")
            if ran["refusal"]:
                raise Blocked(ran["refusal"])
            if check.source:
                # A static-map gate sweeps one source kind (verify.plan).
                asked = [
                    f"{s['id']}: {signal}"
                    for s in run["steps"] if s["kind"] == check.source
                    for signal in unanswered(path, s["id"])
                ]
            else:
                # An auto_stage gate is a checkpoint over the whole ticket so
                # far: every earlier step's unanswered signals are questions
                # this pass must not skip (_block_earlier_open_signals' sweep,
                # gathered so the message can name them all).
                gate_pos = next((i for i, s in enumerate(run["steps"]) if s["id"] == step["id"]), 0)
                asked = [
                    f"{s['id']}: {signal}"
                    for s in run["steps"][:gate_pos]
                    for signal in unanswered(path, s["id"])
                ]
            if asked:
                raise Blocked(
                    "AUTO refused: signals still wait for a person's decision — "
                    + "; ".join(asked)
                    + " — ask, then: workflow.py decide <step> --signal ..."
                )
            step["auto"] = {key: ran[key] for key in ("stage", "log", "exit", "sha256")}
            step["evidence"] = check.log
            # The same pass that cleared the gate stands in for the person on
            # plan.yaml itself: the verifier refuses to run while accepted is
            # false, so without this write the wave stalls on a signoff the
            # machine check already made (chat-confirm-signoff.md AUTO table,
            # `plan.yaml` row). human_signoff stays PENDING for the person.
            if gate_type(step) == "accepted_plan":
                _auto_accept_plan(ticket_of(path), check.log)
        elif status == "AUTO":
            raise Blocked("AUTO is only for a human.gate that declares auto_tiers")
        verifier = kind_agents.KIND_VERIFIER.get(step["kind"])
        if verifier and status == "PASS":
            if args.verified_by != verifier or not args.verify_evidence:
                raise Blocked(
                    f"{step['kind']} needs independent verification: "
                    f"--verified-by {verifier} --verify-evidence <its report>"
                )
        held = step.get("lease") or {}
        purpose = lease_purpose(run, step) if status == "PASS" else None
        shard_ids = fanout_shard_ids(path, step, session_repo(args.repo)) or []
        shard_maps = step.get("shard_leases") or {}
        if purpose and shard_ids:
            missing = [
                sid for sid in shard_ids
                if not str((shard_maps.get(sid) or {}).get("id") or "")
            ]
            if missing:
                raise Blocked(
                    f"{step['id']} is FANOUT; missing a lease for "
                    + ", ".join(missing)
                    + f"; workflow.py delegate {step['id']} --shard <id> for each"
                )
            now_ids = sorted(str((shard_maps.get(sid) or {}).get("id") or "") for sid in shard_ids)
            if now_ids != list(pre.get("shard_lease_ids") or []):
                raise Blocked(f"{step['id']} changed while it was being recorded; record again")
        elif purpose:
            if not held.get("id") and purpose == "verify":
                raise Blocked(
                    f"{step['id']} writes ticket artifacts and was never given a verify lease: "
                    f"workflow.py delegate {step['id']} before the verifier starts"
                )
            if not held.get("id"):
                raise Blocked(
                    f"{step['id']} writes product code and was never given a write lease: "
                    f"workflow.py delegate {step['id']} before the agent starts"
                )
            changed = changed_paths(path, step["id"])
            if changed != list(pre.get("changed") or []) or str(held.get("id") or "") != str(pre.get("lease_id") or ""):
                raise Blocked(f"{step['id']} changed while it was being recorded; record again")
        if verifier and status == "PASS":
            # After the write-lease gate: --verified-by alone is not enough (E3.2).
            lease_gap = independent_verify_lease_refusal(step, verifier)
            if lease_gap:
                raise Blocked(lease_gap)
            now_v = step.get("verify_lease") or {}
            if (
                str(now_v.get("id") or "") != str(pre.get("verify_lease_id") or "")
                or str(now_v.get("agent") or "") != str(pre.get("verify_lease_agent") or "")
            ):
                raise Blocked(f"{step['id']} changed while it was being recorded; record again")
            refusal = independent_refusal(path, step, verifier, args.verify_evidence)
            if refusal:
                raise Blocked(refusal)
            step["verification"] = {"by": args.verified_by, "evidence": args.verify_evidence, "at": now()}
            step.pop("machine_state", None)
        pairs = [
            (str(item["id"]), str(item["token"]))
            for item in _held_maps(step)
            if item.get("id") and item.get("token")
        ]
        if pairs:
            # Released after the record is durable. Popping here would throw
            # the token away before release is known to have succeeded.
            done["release"] = pairs
        if status == "PASS":
            if _drive_is_auto():
                settled = _settle_open_signals_under_drive(run, path)
                if settled:
                    done["drive_auto_decided"] = settled
            open_signals = unanswered(path, step["id"])
            if open_signals:
                if _drive_is_auto():
                    relax = drive_mode.solo_e2e(session_repo(args.repo))
                    if all(hard_held_signal(s, relax_solo=relax) for s in open_signals):
                        if relax and not any(
                            hard_held_signal(s) for s in open_signals
                        ):
                            # solo_e2e: every hold marker left is a relaxed
                            # unseal/reopen word — adoptable with a
                            # recommendation, not a mid-chain question.
                            hint = drive_mode.decide_hint(
                                step["id"], str(run.get("feature") or ""),
                            )
                            raise Blocked(
                                f"{step['id']} has signals waiting: "
                                + "; ".join(open_signals)
                                + f" — solo_e2e: reopen needs no ask, stamp the "
                                f"recommend and {hint}"
                            )
                        raise Blocked(
                            f"{step['id']} has signals waiting: "
                            + "; ".join(open_signals)
                            + " — drive=auto: hard holds still ask the person"
                        )
                    try:
                        import drive_mode  # noqa: WPS433

                        hint = drive_mode.decide_hint(
                            step["id"], str(run.get("feature") or ""),
                        )
                    except Exception:
                        hint = (
                            f"workflow.py decide {step['id']} --all-open "
                            "--source auto --recommend <档>"
                        )
                    raise Blocked(
                        f"{step['id']} has signals waiting: "
                        + "; ".join(open_signals)
                        + f" — drive=auto: stamp RECOMMEND / "
                        f"or PASS+[承重] default, then {hint}"
                    )
                raise Blocked(
                    f"{step['id']} has signals waiting for a person's decision: "
                    + "; ".join(open_signals)
                    + f" — ask, then: workflow.py decide {step['id']} --signal ..."
                )
            if step["kind"] == "human.gate" and not is_decision_gate(step):
                _block_earlier_open_signals(run, step, path)
        if "status" in step:
            note = args.note or "recorded again"
            run.setdefault("revisions", []).append(
                {"at": now(), "step": step["id"], "note": f"{step['status']} -> {status}: {note}"}
            )
        elif args.note:
            step["note"] = args.note
        step["status"] = status
        step["at"] = now()
        if args.evidence:
            step["evidence"] = args.evidence
        if pre.get("accepted_findings"):
            step["accepted_findings"] = dict(pre["accepted_findings"], at=now())
        branched = _take_branch(run, step, status)
        done["branch"] = branched
        if any(s.get("status") in STEP_STOP and not s.get("branch_to") for s in run["steps"]):
            run["status"] = "blocked"
        elif current_step(run) is None:
            run["status"] = "done"
        else:
            run["status"] = "running"
        stamp_open_group(run, ticket_of(path))
        errors: list[str] = []
        check_run(run, path, errors)
        if errors:
            raise Blocked("; ".join(errors))
        # Stage-handoff snapshot (proposal 20261123): the stage on
        # deliver.yaml moves when a stage closes. Record it here so next /
        # drive can see the flip and demand a fresh session before
        # delegating into the new stage. --new-session (or the first
        # record from a fresh session, told by session-context's RESUME
        # line) digests the pending hop instead of adding one.
        snapshot_stage_hop(run, path)
        if args.new_session:
            hops = stage_hops(run)
            if hops and not hops[-1].get("session"):
                hops[-1]["session"] = True
                hops[-1]["session_at"] = now()
        done["run"] = run
        done["step"] = step
        return run

    save_run(path, mutate)
    run, step = done["run"], done["step"]
    # The report is a view of the run. Write it only after run.yaml is the
    # new bytes, so a failed save cannot leave the report ahead of the run.
    write_report(path, run)
    release_kept(path, done.get("release") or [])
    if done.get("branch"):
        which = "fail" if status == "FAIL" else "pass"
        print("BRANCH %s %s -> %s" % (step["id"], which, done["branch"]))
    elif status in STEP_STOP:
        ask = (run.get("policy") or {}).get("on_fail") == "ask"
        if ask and _drive_is_auto():
            tail = (
                "drive=auto: write recommend, then decide --all-open --source auto "
                "(hard holds still ask); or fix and record again"
            )
        elif ask:
            tail = "ask the person how to go on"
        else:
            tail = "stop; fix and record again"
        print(f"BLOCKED {step['id']} {status}; " + tail)
    print("\n".join(next_line(run)))
    return 0


def cmd_delegate(args: argparse.Namespace) -> int:
    """Hand the current step, or every open agent step, to its agent."""
    path = find_run(args)
    run = load_yaml(path) or {}
    _settle_ticket_under_drive(run, args)
    _settle_open_signals_under_drive(run, path)
    if args.open:
        if args.step:
            raise SystemExit("delegate --open does not take a step")
        opened = [
            step for step in open_steps(run)
            if kind_agents.KIND_AGENTS.get(step["kind"], "-") != "-"
        ]
        if not opened:
            raise Blocked("no open agent step to delegate")
        print(f"WAVE {opened[0].get('group') or '-'} " + " ".join(step["id"] for step in opened))
        for step in opened:
            args.step = step["id"]
            delegate_one(args, path)
        return 0
    if not args.step:
        raise SystemExit("delegate needs a step, or --open for the current wave")
    return delegate_one(args, path)


def delegate_one(args: argparse.Namespace, path: Path) -> int:
    """Hand one open step to its agent, with a write lease when it writes code."""
    # A recorded step can still hold a token when the release that followed
    # the record failed. Free those before taking another lease on this feature.
    prior = load_yaml(path) or {}
    stale = [
        pair for step in (prior.get("steps") or [])
        if "status" in step
        for pair in live_tokens({"steps": [step]})
    ]
    if stale:
        failed = release_kept(path, stale)
        if failed:
            raise Blocked(
                "a recorded step still holds "
                + ", ".join(failed)
                + "; its token is in run.yaml, release it before delegating again"
            )
    shard = str(getattr(args, "shard", "") or "").strip()
    sidecar = path.with_name(f"lease-{args.step}{('-' + shard) if shard else ''}.token")
    if sidecar.is_file():
        lines = sidecar.read_text(encoding="utf-8").splitlines()
        if len(lines) >= 2:
            try:
                idev("lease", "release", lines[0], "--token", lines[1])
                print(f"LEASE {lines[0]} released")
            except Blocked as exc:
                raise Blocked(
                    f"lease {lines[0]} was acquired but never saved ({sidecar}); "
                    f"release failed ({exc}). The token is still in that file."
                ) from exc
        sidecar.unlink(missing_ok=True)
    marked: dict = {}

    def mark(run: dict) -> dict:
        if not run or "steps" not in run:
            raise Blocked(f"{path} is empty or unreadable; not overwriting it")
        if run["status"] not in ("running", "blocked"):
            raise Blocked(f"run is {run['status']}; start a new one")
        step = next((s for s in run["steps"] if s["id"] == args.step), None)
        if step is None:
            raise Blocked(f"no step {args.step} in this run")
        if not _step_open(run, step):
            raise Blocked(f"{args.step} is not the current step")
        agent = kind_agents.KIND_AGENTS.get(step["kind"], "-")
        if agent == "-":
            raise Blocked(f"{step['kind']} stays with the conductor; nothing to delegate")
        held = step.get("lease") or {}
        for_verify = bool(getattr(args, "verify", False))
        if for_verify:
            if shard:
                raise Blocked("delegate --verify does not take --shard")
            verifier = kind_agents.KIND_VERIFIER.get(step["kind"])
            if not verifier:
                raise Blocked(
                    f"{step['kind']} has no independent verifier; "
                    "delegate without --verify"
                )
            writer = str((step.get("delegated") or {}).get("agent") or "")
            if not writer:
                raise Blocked(
                    f"delegate {args.step} first; --verify follows the writer's handoff"
                )
            if writer == verifier:
                raise Blocked(
                    f"{verifier} is the writer of {args.step}; "
                    "independent verification has to come from the other agent"
                )
            own = step.get("verify_lease") or {}
            if own.get("token"):
                raise Blocked(
                    f"{args.step} already holds verify lease {own['id']}; "
                    "record the step to release it"
                )
            # Project as verifying without a STEP_STATUS stamp (check_run).
            step["machine_state"] = "verifying"
            stamp_open_group(run, ticket_of(path))
            marked.update(
                agent=verifier, lease="verify", verify=True,
                tier=risk_tier_of(run, path), feature_id=feature_id(run, path),
                shard="", kind=step["kind"], slug=str(run.get("feature") or ""),
            )
            return run
        if shard:
            ids = fanout_shard_ids(path, step, session_repo(args.repo)) or []
            if shard not in ids:
                raise Blocked(
                    f"{args.step} has no FANOUT shard {shard}; "
                    "run fanout.py assess and pass one of its SHARD ids"
                )
            if held.get("token"):
                raise Blocked(
                    f"{args.step} already holds ticket-wide lease {held['id']}; "
                    "record the step before taking shard leases"
                )
            own = (step.get("shard_leases") or {}).get(shard) or {}
            if own.get("token"):
                raise Blocked(f"{args.step} shard {shard} already holds lease {own['id']}")
            activity = _fanout_activity(step)
            manifest = safeyaml.mapping(fanout_manifest(path, activity, session_repo(args.repo))) or {}
            item = next((row for row in manifest.get("shards") or [] if row.get("id") == shard), None)
            if not isinstance(item, dict):
                raise Blocked(f"{args.step} shard {shard} disappeared from the manifest; assess again")
            marked["writes"] = [str(w) for w in (item.get("writes") or [])]
        elif fanout_shard_ids(path, step, session_repo(args.repo)):
            if getattr(args, "open", False):
                print(
                    f"SKIP {args.step} is FANOUT; "
                    f"workflow.py delegate {args.step} --shard <id> for each shard"
                )
                marked["skip"] = True
                return run
            raise Blocked(
                f"{args.step} is FANOUT; "
                f"workflow.py delegate {args.step} --shard <id> for each shard"
            )
        elif held.get("token"):
            raise Blocked(f"{args.step} already holds lease {held['id']}; record the step to release it")
        step["delegated"] = {"agent": agent, "at": now()}
        stamp_open_group(run, ticket_of(path))
        marked.update(
            agent=agent, lease=lease_purpose(run, step), tier=risk_tier_of(run, path),
            feature_id=feature_id(run, path), shard=shard,
            kind=step["kind"], slug=str(run.get("feature") or ""),
        )
        return run

    save_run(path, mark)
    if marked.get("skip"):
        return 0
    who = f"DELEGATE {args.step} -> {marked['agent']}"
    if shard:
        who += f" shard {shard}"
    print(who)
    if not marked["lease"]:
        print("LEASE none (this kind does not write product code)")
        return 0
    purpose = marked["lease"]
    ticket = None
    if purpose == "verify":
        repo = session_repo(args.repo)
        ticket = ticket_dir_repo_relative(path, repo)
        slug = str(marked.get("slug") or "")
        if (marked.get("kind") in doc_home.PROCESS_KINDS and repo is not None
                and slug and slug != "-"):
            work = doc_home.work_dir(repo.resolve(), slug)
            try:
                ticket = work.relative_to(repo.resolve()).as_posix()
            except ValueError:
                pass
        if shard:
            import fanout  # noqa: PLC0415 - shard globs only
            try:
                paths = fanout.lease_globs(ticket, marked.get("writes") or [])
            except ValueError as exc:
                raise Blocked(f"shard {shard} writes are not lease paths: {exc}") from exc
        else:
            paths = [f"{ticket}/**"]
    else:
        paths = write_lease_paths(path, shard, marked.get("writes") or [])
    acquire = [
        "lease", "acquire", "--run", str(path), "--step", args.step, "--risk", marked["tier"],
        "--feature-id", marked["feature_id"], "--agent", marked["agent"],
    ]
    if purpose == "verify":
        acquire += ["--purpose", "verify", "--ticket-dir", ticket]
        if shard:
            acquire += [a for p in paths for a in ("--write-path", p)]
    else:
        acquire += [a for p in paths for a in ("--write-path", p)]
    out = idev(*acquire)

    def hold(run: dict) -> dict:
        step = next(s for s in run["steps"] if s["id"] == args.step)
        entry = {
            "id": out["lease_id"], "token": out["token"], "fencing": out["fencing"],
            "paths": paths, "agent": marked["agent"],
        }
        if marked.get("verify"):
            step["verify_lease"] = entry
        elif shard:
            step.setdefault("shard_leases", {})[shard] = entry
        else:
            step["lease"] = entry
        return run

    try:
        save_run(path, hold)
    except BaseException as exc:
        # The token exists only in this process until hold writes it. Release
        # while we still have it; if that also fails, keep it beside the run.
        try:
            idev("lease", "release", out["lease_id"], "--token", out["token"])
        except Blocked as rel:
            sidecar.write_text(out["lease_id"] + "\n" + out["token"] + "\n", encoding="utf-8")
            os.chmod(sidecar, 0o600)
            raise Blocked(
                f"lease {out['lease_id']} was acquired but not saved, and releasing it failed ({rel}); "
                f"the token is in {sidecar}"
            ) from exc
        raise Blocked(
            f"lease {out['lease_id']} was acquired but not saved ({exc}); it was released, delegate again"
        ) from exc
    print(f"LEASE {out['lease_id']} fencing={out['fencing']} for {out['agent']} until {out['expires_at']}")
    print("LEASE paths " + ", ".join(paths))
    return 0


REPORT_STATUS = delegation_return.line_field("STATUS", r"(\S+)")
REPORT_EVIDENCE = delegation_return.line_field("EVIDENCE")
NO_GUIDE = ("", "无", "none", "-")


def _report_status(raw: str) -> str:
    try:
        import drive_mode  # noqa: WPS433

        status = drive_mode.report_status(raw)
        if status:
            return status
    except Exception:
        pass
    hit = REPORT_STATUS.search(raw)
    return hit.group(1).split("(")[0].upper() if hit else ""


def _report_evidence(raw: str) -> str:
    hit = REPORT_EVIDENCE.search(raw)
    return hit.group(1).strip() if hit else ""


def _raw(record: dict | None) -> str:
    return str(((record or {}).get("report") or {}).get("raw") or "").strip()


def brief_path(run_path: Path, run: dict, step_id: str, verify: bool = False, shard: str = "") -> Path:
    """Where step leaves the brief that land reads: beside the run, apart from the records."""
    mark = f"--{shard}" if shard else ""
    suffix = ".verify" if verify else ""
    return run_path.parent / "briefs" / f"{run.get('run_id') or 'run'}--{step_id}{mark}{suffix}.yaml"


def handed_guide(run_path: Path, step_id: str) -> str:
    """The GUIDE the last other role left for whoever works next."""
    found = ("", "")
    for path in run_records(run_path):
        data = safeyaml.mapping(path) or {}
        guide = str(data.get("guide") or "").strip()
        if guide not in NO_GUIDE and str(data.get("step")) != step_id and str(data.get("at") or "") >= found[0]:
            found = (str(data.get("at") or ""), guide)
    return found[1]


def attempt_record(run_path: Path, step_id: str, attempt: int, verifier: bool) -> tuple[Path, dict] | None:
    """This run's writer record of one attempt, or the verification beside it."""
    for path in run_records(run_path):
        data = safeyaml.mapping(path) or {}
        if (str(data.get("step")) == step_id and (str(data.get("role") or "").lower() == "verifier") == verifier
                and safeyaml.as_int(data.get("attempt"), 1) == attempt):
            return path, data
    return None


def verification_of(run_path: Path, step_id: str, attempt: int) -> dict | None:
    found = attempt_record(run_path, step_id, attempt, verifier=True)
    return found[1] if found else None


def saved_brief(path: Path) -> dict:
    return (safeyaml.mapping(path) or {}) if path.is_file() else {}


def prior_failure(run_path: Path, record: dict) -> str:
    """Why the last attempt did not pass, for the agent that goes again."""
    status = _report_status(_raw(record)) or str((record.get("report") or {}).get("status") or "?")
    failed = [f"{k}={v}" for k, v in sorted((record.get("checks") or {}).items())
              if isinstance(v, str) and v.startswith("FAIL")]
    said = f"上次 STATUS={status}"
    if failed:
        said += f",但有 {len(failed)} 项检查未过,这些是本次必须修掉的: " + "; ".join(failed)
    evidence = _report_evidence(_raw(record))
    if evidence:
        said += f"。上次证据: {evidence}"
    check = verification_of(run_path, str(record.get("step")), safeyaml.as_int(record.get("attempt"), 1))
    if check and _report_status(_raw(check)) != "PASS":
        said += (f"。复核 {check.get('agent')} STATUS={_report_status(_raw(check)) or '?'},"
                 f"证据 {_report_evidence(_raw(check)) or '见复核留痕'}")
    said += "。只改上面点名的失败项和证据路径，不重判上次产物，不索取上次推理。"
    return said


def _freeze_header(brief: dict, step: dict, previous: dict | None, agent_name: str) -> None:
    """The system and tool assembly this dispatch will show, copied into the brief."""
    name = agent_name or kind_agents.KIND_AGENTS.get(step["kind"], "")
    if not name or name == "-":
        return
    head = step_packet.header(name)
    brief["request_header"] = head
    prev = previous if isinstance(previous, dict) else {}
    if str(prev.get("agent") or name) != name:
        return
    old = (prev.get("brief") or {}).get("request_header") if isinstance(prev.get("brief"), dict) else {}
    if not isinstance(old, dict):
        return
    old_sha = str(old.get("sha256") or "")
    new_sha = str(head.get("sha256") or "")
    if old_sha and new_sha and old_sha != new_sha:
        brief["header_changed"] = {"from": old_sha, "to": new_sha}


def _prior_art(brief: dict, step: dict, ticket: Path, root: Path | None, feature: str) -> list[str]:
    """Confirmed prior art for this step's scope, through the shared reader.

    Keep the delegation-brief scope exactly as before: feature, label,
    explicit scope, write roots, and shard root. Stage-entry advice is a
    separate concern and may use the stage; this brief must not silently grow
    a broader scope.
    """
    return prior_art.lines(
        ticket,
        kernel_root() / "state",
        feature,
        label=str(step.get("label") or ""),
        scope=str(brief.get("scope") or ""),
        writes=[str(item) for item in brief.get("writes") or []],
        shard=str(brief.get("shard") or ""),
        repo=root,
    )


def compose_brief(run_path: Path, run: dict, step: dict, repo: Path | None,
                  previous: dict | None = None, **extra: str) -> dict:
    """The brief of references/agents.md, from what the run, the ticket and the registry already say."""
    agent_name = str(extra.pop("agent", "") or "")
    page = KINDS.get(step["kind"], "")
    root = repo or next((p for p in ticket_of(run_path).parents if (p / ".git").is_dir()), None)
    brief = {
        "ticket_home": ticket_dir_repo_relative(run_path, repo),
        "repo": str(root or ""),
        "stage": deliver_stage(run_path),
        "risk_tier": risk_tier_of(run, run_path),
        "must_read": str(kernel_root() / page) if page and page != "-" else "",
        "idev_root": str(kernel_root()),
        "with": dict(step.get("with") or {}),
    }
    if (step.get("with") or {}).get("artifact"):
        brief["artifact"] = str(step["with"]["artifact"])
    if step.get("label"):
        brief["label"] = str(step["label"])
    if step.get("writes"):
        brief["writes"] = [str(w) for w in step["writes"]]
    guide = handed_guide(run_path, step["id"])
    if guide:
        brief["guide"] = guide
    brief.update({k: v for k, v in extra.items() if v})
    progress = _progress_line(run)
    if progress:
        brief["progress"] = progress
    _freeze_header(brief, step, previous, agent_name)
    ticket = ticket_of(run_path)
    step_id = str(step.get("id") or "")
    brief = step_packet.attach(brief, ticket, step_id)
    prior = _prior_art(brief, step, ticket, root, str(run.get("feature") or ""))
    if prior:
        brief["prior_art"] = prior
    # Scene-driven tool hints (references/tool-calls.yaml): which optional
    # external tool this kind reaches for. Stored in the brief so the record
    # shows what the executor was told; fail-open by contract (tool_calls).
    try:
        import tool_calls  # noqa: PLC0415 — same lazy import land uses

        hints = tool_calls.lines(
            str(step.get("kind") or ""), str(brief.get("stage") or ""), root,
            ticket, str(run.get("feature") or ""),
        )
        if hints:
            brief["tool_hints"] = hints
    except Exception as exc:  # noqa: BLE001 — optional advice must not block the brief
        print(f"WARN 工具提示组不出来，本步没有可用工具行: {exc}", file=sys.stderr)
    if brief.get("prior_failure") and root is not None:
        skip = set()
        page = str(brief.get("must_read") or "")
        end = brief.get("packet_end")
        if page and end:
            skip.add(f"{page}:1:{end}")
        brief.update(read_ledger.project(ticket, step_id, root, skip))
    return brief


def _print_replay(brief: dict) -> None:
    if not brief.get("prior_failure"):
        return
    print("重放: 本步换了新的上下文。上下文行是日志里 sha256 仍一致的原文。没有出现在本包里的旧正文，不要当作已经读过。")
    for block in brief.get("context_blocks") or []:
        print(f"上下文: {block['span']} sha256={block['sha256']}")
        print(block["text"])
    for row in brief.get("context_stale") or []:
        print(f"上下文失效: {row['span']} {row.get('reason') or '文件已变'}，这一段不算上下文")
    for row in brief.get("context_omitted") or []:
        print(f"上下文未放入: {row['span']} sha256={row['sha256']} 本轮上下文是新的，需要时 load 这一段")
    for row in brief.get("context_pruned") or []:
        print(f"上下文剪除: {row['span']} sha256={row['sha256']} {row.get('reason') or '不在本次改动邻域内'}")
    for row in brief.get("context_refused") or []:
        print(f"上下文拒绝: {row['span']} 不在仓根内")


def print_brief(run: dict, step: dict, agent: str, attempt: int, brief: dict, role: str = "") -> None:
    print(f"BRIEF {step['id']} -> {agent}{' verify' if role else ''} attempt {attempt}")
    stored = brief.get("request_header") if isinstance(brief.get("request_header"), dict) else {}
    head = stored or step_packet.header(agent)
    if head.get("sha256"):
        print(f"请求头: agent={head.get('agent') or agent} sha256={head['sha256']} tools={head.get('tools') or ''}")
    else:
        print(f"请求头: agent={agent} 定义文件缺失")
    changed = brief.get("header_changed") if isinstance(brief.get("header_changed"), dict) else {}
    if changed.get("from") and changed.get("to"):
        print(f"请求头变更: {changed['from']} → {changed['to']}。执行者定义和上一回不是同一份。")
    print(f"票目录: {brief['ticket_home']}")
    print(f"仓根: {brief['repo']}")
    print(f"feature / stage / risk_tier: {run.get('feature')} / {brief['stage'] or '-'} / {brief['risk_tier'] or '-'}")
    print(f"本步: {step['id']}  kind={step['kind']}  label={brief.get('label', '')}  with={brief['with']}")
    print(f"attempt: {attempt}")
    if brief.get("prior_failure"):
        print(f"prior_failure: {brief['prior_failure']}")
    _print_replay(brief)
    print(f"必读: {brief['must_read']}")
    if brief.get("packet_text"):
        print(
            f"步进: {brief['must_read']} sha256={brief['packet_sha256']} "
            f"行 1-{brief['packet_end']}"
        )
        print(brief["packet_text"])
    if "packet_includes" in brief:
        names = brief.get("packet_includes") or []
        print("包含: " + (", ".join(names) if names else "无"))
    if brief.get("pattern_hints"):
        print("arch 预判(候选非授权,编码 §0 独立对表,零命中即推翻;回报 FORECAST 行交代):")
        for row in brief["pattern_hints"]:
            print(
                "  - %s: %s → %s" % (
                    row.get("slice_id") or "-",
                    row.get("signal") or "-",
                    row.get("candidates") or "-",
                )
            )
    print(f"IDEV_ROOT: {brief['idev_root']}")
    if brief.get("artifact"):
        print(f"artifact: {brief['artifact']}")
    print("禁止: 写 sealed/accepted/aligned/resolved/reopen_baseline/semantic_gate.*;改密封基线正文")
    # The report skeleton, generated from the same conditions run_checks gates
    # on (一数一源): a fresh-context agent that starts with every required
    # line does not lose a round to a missing declaration.
    import delegation  # noqa: PLC0415 - same lazy import land uses

    skeleton = delegation.report_lines(str(step.get("kind") or ""), agent, brief)
    print("回报: 按你定义里的回报格式,STATUS + EVIDENCE 必填;本步必填行骨架如下,缺的行写「无」,不要整行省略:")
    for line in skeleton:
        print("  " + line)
    if _drive_is_auto():
        print(
            "DRIVE: 若回报会出 SIGNAL/[承重]，另起一行盖 RECOMMEND: <档>（或 AI建议:），"
            "land/next 按建议代决；硬停点仍问人"
        )
    if brief.get("guide"):
        print(f"领域约束: {brief['guide']}")
    if brief.get("shard"):
        print(f"分片: {brief['shard']}")
    if brief.get("writes"):
        print("只写: " + ", ".join(brief["writes"]))
    if brief.get("scope"):
        print(f"范围: {brief['scope']}")
    if brief.get("scan"):
        print(f"扫描: {brief['scan']}")
    if brief.get("verifies"):
        print(f"复核对象: {brief['verifies']}(写手这次的回报与改动,独立判断,不改写手的代码)")
    for line in brief.get("prior_art") or []:
        print(f"既往: {line}")
    if brief.get("prior_art"):
        print("既往说明: 这是约束不是答案,仍以本轮证据为准。没列出的不代表没有,也不要因为列了就不查")
    for line in brief.get("tool_hints") or []:
        print(f"可用工具: {line}")
    if brief.get("tool_hints"):
        print("可用工具说明: 这是提示不是门禁,按 boundary 页的规则调用与消费;缺席/失败打 UNPROVEN 不因此降级;没列的不跑")
    progress = str(brief.get("progress") or "") or _progress_line(run)
    if progress:
        print(progress)
    print("END BRIEF")


def save_brief(path: Path, run: dict, step: dict, agent: str, attempt: int, brief: dict, **extra: str) -> None:
    payload = {"run_id": str(run.get("run_id") or ""), "step": step["id"], "kind": step["kind"],
               "agent": agent, "attempt": attempt, "started_at": now(), "brief": brief}
    payload.update({k: v for k, v in extra.items() if v})
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _ticket_run(args: argparse.Namespace) -> tuple[Path, dict, dict]:
    path = find_run(args)
    if path.name != "run.yaml":
        raise Blocked("step and land keep delegation records, which need a ticket run: start it with --feature")
    run = load_yaml(path) or {}
    step = next((s for s in run.get("steps") or [] if s["id"] == args.step), None)
    if step is None:
        raise Blocked(f"no step {args.step} in this run")
    if kind_agents.KIND_AGENTS.get(step["kind"], "-") == "-":
        raise Blocked(f"{step['kind']} stays with the conductor; nothing to delegate")
    return path, run, step


def _locate(args: argparse.Namespace, **extra: Any) -> argparse.Namespace:
    # new_session defaults False here too: land's internal record rides the
    # same session that landed the report (stage hops stay undigested).
    extra.setdefault("new_session", False)
    return argparse.Namespace(repo=args.repo, feature=args.feature, run=args.run, step=args.step, **extra)


def _shard_writer(path: Path, step_id: str, shard: str) -> dict | None:
    """The newest writer record for one shard. Other shards of the step do not count."""
    best: tuple[int, dict] | None = None
    for record_path in run_records(path):
        data = safeyaml.mapping(record_path) or {}
        if str(data.get("step")) != step_id or str(data.get("shard") or "") != shard:
            continue
        if str(data.get("role") or "").lower() == "verifier":
            continue
        attempt = safeyaml.as_int(data.get("attempt"), 1)
        if best is None or attempt > best[0]:
            best = (attempt, data)
    return best[1] if best else None


def _shard_fields(args: argparse.Namespace, path: Path, shard: str) -> dict:
    run = load_yaml(path) or {}
    step = next(item for item in run["steps"] if item["id"] == args.step)
    data = safeyaml.mapping(fanout_manifest(path, _fanout_activity(step), session_repo(args.repo))) or {}
    item = next((row for row in data.get("shards") or [] if str(row.get("id")) == shard), None)
    if not isinstance(item, dict):
        raise Blocked(f"{args.step} shard {shard} disappeared from the manifest; assess again")
    return {
        "shard": shard,
        "writes": [str(w) for w in (item.get("writes") or []) if str(w).strip()],
        "scope": str(item.get("scope") or ""),
    }


def _apply_shard(brief: dict, fields: dict) -> None:
    brief["shard"] = fields["shard"]
    if fields["writes"]:
        brief["writes"] = fields["writes"]
    if fields["scope"]:
        brief["scope"] = fields["scope"]


def _delegate_shard(args: argparse.Namespace, path: Path, shard: str) -> None:
    try:
        delegate_one(_locate(args, shard=shard, verify=False, open=False), path)
    except Blocked as exc:
        if "already holds lease" not in str(exc):
            raise
        print(f"DELEGATE {args.step} shard {shard} (lease stands)")


def _emit_step_brief(args: argparse.Namespace, path: Path, shard: str) -> int:
    run = load_yaml(path) or {}
    step = next(item for item in run["steps"] if item["id"] == args.step)
    agent = kind_agents.KIND_AGENTS[step["kind"]]
    last = _shard_writer(path, step["id"], shard) if shard else latest_delegation(path, step["id"])
    attempt = safeyaml.as_int((last or {}).get("attempt"), 0) + 1
    failure = prior_failure(path, last) if last else ""
    brief = compose_brief(path, run, step, session_repo(args.repo), last,
                          prior_failure=failure, agent=agent)
    if shard:
        _apply_shard(brief, _shard_fields(args, path, shard))
    if str(getattr(args, "prep_log", "") or ""):
        brief["scan"] = str(args.prep_log)
    save_brief(brief_path(path, run, step["id"], shard=shard), run, step, agent, attempt, brief)
    print_brief(run, step, agent, attempt, brief)
    flag = f" --shard {shard}" if shard else ""
    print(f"LAND send the brief to {agent}; with its report: "
          f"workflow.py land {step['id']}{flag} --feature {run.get('feature')} --report -")
    if shard:
        print(f"SHARD do not record {step['id']} until fanout.py merge")
    return 0


def cmd_step(args: argparse.Namespace) -> int:
    """Hand a step, or one fanout shard, to its agent and print the filled brief."""
    path, run, step = _ticket_run(args)
    block = agent_feedback_block(run, path)
    if block:
        print(block, file=sys.stderr)
        raise Blocked(block)
    _refuse_undigested_stage_hop(run, path)
    _settle_ticket_under_drive(run, args)
    _settle_open_signals_under_drive(run, path)
    shard = str(getattr(args, "shard", "") or "").strip()
    agent = kind_agents.KIND_AGENTS[step["kind"]]
    if shard:
        _delegate_shard(args, path, shard)
    elif (step.get("delegated") or {}).get("agent"):
        print(f"DELEGATE {step['id']} -> {agent} (already delegated; its lease stands)")
    else:
        delegate_one(_locate(args, shard="", verify=False, open=False), path)
    return _emit_step_brief(args, path, shard)


def write_record(record: dict, feature: str, repo: str) -> int:
    """delegation.py write, as the conductor runs it: same checks, same lines, same exit codes."""
    command = [sys.executable, str(Path(__file__).resolve().parent / "delegation.py")]
    if repo:
        command += ["--repo", repo]
    done = subprocess.run(command + ["write", "--feature", feature, "--file", "-"],
                          input=json.dumps(record, ensure_ascii=False), capture_output=True, text=True)
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    return done.returncode


def _shard_record(step: dict, shard: str, saved: dict, raw: str) -> dict:
    return {
        "step": step["id"], "kind": step["kind"], "agent": kind_agents.KIND_AGENTS[step["kind"]],
        "attempt": safeyaml.as_int(saved.get("attempt"), 1), "shard": shard,
        "started_at": saved.get("started_at"), "finished_at": now(), "brief": saved.get("brief") or {},
        "report": {"status": _report_status(raw), "evidence": _report_evidence(raw), "raw": raw},
    }


def _land_shard(args: argparse.Namespace, path: Path, raw: str) -> int:
    run = load_yaml(path) or {}
    step = next(item for item in run["steps"] if item["id"] == args.step)
    shard = str(args.shard).strip()
    saved = saved_brief(brief_path(path, run, step["id"], shard=shard))
    if not saved or str(saved.get("run_id")) != str(run.get("run_id") or ""):
        raise Blocked(f"no brief for {step['id']} shard {shard}: workflow.py step {step['id']} --shard {shard} first")
    previous = _shard_writer(path, step["id"], shard)
    if previous is not None and raw == _raw(previous):
        print(f"SHARD {shard} already recorded")
        return 0
    if previous is not None and safeyaml.as_int(saved.get("attempt"), 1) <= safeyaml.as_int(previous.get("attempt"), 1):
        raise Blocked(f"{step['id']} shard {shard} attempt {previous.get('attempt')} is already recorded")
    code = write_record(_shard_record(step, shard, saved, raw), str(run.get("feature") or ""), args.repo)
    if code not in (0, 1):
        return code
    if _agent_findings(path, step["id"], shard):
        print(f"SEND BACK {step['id']} shard {shard}: the retry brief follows")
        return _retry_brief(args, path, shard)
    return _close_shards(args, path)


def _agent_findings(path: Path, step_id: str, shard: str) -> bool:
    """True when this shard's latest report still fails an agent check."""
    last = _shard_writer(path, step_id, shard) or {}
    checks = last.get("checks") if isinstance(last.get("checks"), dict) else {}
    return any(key != "brief-complete" and str(value).startswith("FAIL") for key, value in checks.items())


def _close_shards(args: argparse.Namespace, path: Path) -> int:
    """Merge once every shard is in. The conductor still records the step."""
    import fanout
    run = load_yaml(path) or {}
    step = next(item for item in run["steps"] if item["id"] == args.step)
    if str(step.get("status") or "") in ("PASS", "FAIL", "SKIPPED", "AUTO"):
        return 0
    repo = session_repo(args.repo)
    ids = fanout_shard_ids(path, step, repo) or []
    pending = [sid for sid in ids if _shard_writer(path, step["id"], sid) is None or _agent_findings(path, step["id"], sid)]
    if not ids or pending:
        print(f"SHARD {args.shard} recorded; do not record {step['id']} until fanout.py merge")
        return 0
    return fanout.merge(str(run.get("feature") or ""), _fanout_activity(step), repo)


def _retry_brief(args: argparse.Namespace, path: Path, shard: str) -> int:
    _emit_step_brief(args, path, shard)
    return 1


def dock(reason: str, detail: str, loop: str = "land") -> None:
    """One observability line: why the outer loop stopped (agents.md「统一停靠表」).

    Assembled from this function's own variables — same exit, same reason.
    To stderr after the payload so consumers parsing stdout see it second;
    it names a stop, never judges the work (proposal 20261117 B2).
    """
    print("DOCK reason=%s loop=%s %s" % (reason, loop, detail), file=sys.stderr)


def cmd_land(args: argparse.Namespace) -> int:
    """Take an agent's report for a step: its record, then the verifier's turn or the step's record."""
    path, run, step = _ticket_run(args)
    _settle_ticket_under_drive(run, args)
    raw = (sys.stdin.read() if args.report in ("", "-") else Path(args.report).read_text(encoding="utf-8")).strip()
    if not raw:
        raise Blocked("land needs the agent's report: --report - with the text on stdin, or a file")
    if str(getattr(args, "shard", "") or "").strip():
        return _land_shard(args, path, raw)
    sid, kind, feature = step["id"], step["kind"], str(run.get("feature") or "")
    agent, verifier = kind_agents.KIND_AGENTS[kind], kind_agents.KIND_VERIFIER.get(kind)
    last = latest_delegation(path, sid)
    if verifier and (step.get("verify_lease") or {}).get("id") and last is not None and raw != _raw(last):
        return land_verification(args, path, run, step, last, raw)

    if last is None or raw != _raw(last):
        saved = saved_brief(brief_path(path, run, sid))
        if not saved or str(saved.get("run_id")) != str(run.get("run_id") or ""):
            raise Blocked(f"no brief for {sid} from this run: workflow.py step {sid} first, and send its brief")
        attempt = safeyaml.as_int(saved.get("attempt"), 1)
        if last is not None and attempt <= safeyaml.as_int(last.get("attempt"), 1):
            raise Blocked(
                f"{sid} attempt {last.get('attempt')} is already recorded from that brief; "
                f"workflow.py step {sid} prints the retry brief (with prior_failure) before the agent goes again"
            )
        code = write_record({
            "step": sid, "kind": kind, "agent": agent, "attempt": attempt,
            "started_at": saved.get("started_at"), "finished_at": now(), "brief": saved.get("brief") or {},
            "report": {"status": _report_status(raw), "evidence": _report_evidence(raw), "raw": raw},
        }, feature, args.repo)
        if code == 2:
            return 2
        last = latest_delegation(path, sid) or {}
    findings = sorted(k for k, v in (last.get("checks") or {}).items()
                      if str(v).startswith("FAIL") and k != "brief-complete")
    if findings and not args.accept_with_findings:
        print(f"SEND BACK {sid}: the report fails {', '.join(findings)}; "
              "the retry brief follows, or land again with "
              "--accept-with-findings \"<why it passes anyway>\"")
        dock("BLOCKED-REPORT", "checks failed: %s" % ",".join(findings))
        return _retry_brief(args, path, "")
    status = _report_status(raw)
    if status == "BLOCKED":
        print(f"STOP {sid} came back BLOCKED: follow the HANDOFF / CONSULT / REBRIEF / SIGNAL lines above, "
              f"then workflow.py step {sid} for the next attempt")
        dock("BLOCKED-REPORT", "agent reported BLOCKED")
        return 1
    asked = unanswered(path, sid)
    if asked and _drive_is_auto():
        try:
            import drive_mode  # noqa: WPS433

            structured = str(status or "").strip()
            stamped, quote = drive_mode.resolve_signal_recommend(
                raw, asked, status=structured,
            )
        except Exception:
            stamped, quote = "", "auto:recommend"
        if stamped:
            decided = _auto_decide_open_signals(path, sid, asked, stamped, quote=quote)
            if decided:
                print("DRIVE_AUTO decided=%d recommend=%s" % (decided, stamped))
                asked = unanswered(path, sid)
    if asked:
        try:
            import drive_mode  # noqa: WPS433

            guide = drive_mode.signal_guide(step=sid, feature=feature)
        except Exception:
            guide = "ask the person; record the answer with workflow.py decide"
        print(
            f"STOP {sid} has signals: {'; '.join(asked)} — {guide}; "
            f"then land the same report again"
        )
        dock("SIGNAL", "unanswered: %s" % "; ".join(asked))
        if _drive_is_auto():
            try:
                import drive_mode  # noqa: WPS433

                if asked and all(hard_held_signal(s) for s in asked):
                    print(
                        "DRIVE_HINT remaining signals are hard holds; "
                        "ask the person (never auto-decide)"
                    )
                else:
                    print("DRIVE_HINT %s" % drive_mode.decide_hint(sid, feature))
                    print(
                        "DRIVE_HINT stamp RECOMMEND: <档> in the report "
                        "to auto-decide on land"
                    )
                    print(
                        "DRIVE_HINT or STATUS: PASS with only [承重] signals "
                        "defaults to recommend=1"
                    )
            except Exception:
                print(
                    "DRIVE_HINT workflow.py decide %s --all-open --source auto "
                    "--recommend <档> --feature %s" % (sid, feature)
                )
        return 1
    if status == "PASS" and verifier:
        if not (step.get("verify_lease") or {}).get("id"):
            delegate_one(_locate(args, shard="", verify=True, open=False), path)
            run = load_yaml(path) or {}
            step = next(s for s in run["steps"] if s["id"] == sid)
        attempt = safeyaml.as_int(last.get("attempt"), 1)
        written = attempt_record(path, sid, attempt, verifier=False)
        target = written[0].relative_to(ticket_of(path)).as_posix() if written else ""
        home = ticket_dir_repo_relative(path, session_repo(args.repo))
        brief = compose_brief(path, run, step, session_repo(args.repo),
                              agent=verifier,
                              verifies=f"{home}/{target}" if target else "")
        save_brief(brief_path(path, run, sid, verify=True), run, step, verifier, attempt, brief,
                   accept_with_findings=args.accept_with_findings)
        print_brief(run, step, verifier, attempt, brief, role="verifier")
        print(f"LAND send the brief to {verifier}; with its report: "
              f"workflow.py land {sid} --feature {feature} --report -")
        return 0
    code = cmd_record(_locate(args, status=status or "UNPROVEN", evidence=_report_evidence(raw), by="", quote="",
                              note="", verified_by="", verify_evidence="",
                              accept_with_findings=args.accept_with_findings))
    brief_path(path, run, sid).unlink(missing_ok=True)
    return code


def land_verification(args: argparse.Namespace, path: Path, run: dict, step: dict, writer: dict, raw: str) -> int:
    sid, kind, feature = step["id"], step["kind"], str(run.get("feature") or "")
    verifier = kind_agents.KIND_VERIFIER[kind]
    attempt = safeyaml.as_int(writer.get("attempt"), 1)
    saved = saved_brief(brief_path(path, run, sid, verify=True))
    if not saved or str(saved.get("run_id")) != str(run.get("run_id") or "") \
            or safeyaml.as_int(saved.get("attempt"), 0) != attempt:
        raise Blocked(f"no verifier brief for {sid} attempt {attempt}: land the writer's report first")
    if raw != _raw(verification_of(path, sid, attempt)):
        code = write_record({
            "step": sid, "kind": kind, "agent": verifier, "role": "verifier",
            "started_at": saved.get("started_at"), "finished_at": now(), "brief": saved.get("brief") or {},
            "report": {"status": _report_status(raw), "evidence": _report_evidence(raw), "raw": raw},
        }, feature, args.repo)
        if code == 2:
            return 2
    status, evidence = _report_status(raw), _report_evidence(raw)
    if status != "PASS":
        print(f"SEND BACK {sid}: {verifier} came back {status or 'without a STATUS'} ({evidence or 'no evidence'}); "
              f"the retry brief for {kind_agents.KIND_AGENTS[kind]} follows")
        return _retry_brief(args, path, "")
    code = cmd_record(_locate(
        args, status="PASS", evidence=_report_evidence(_raw(writer)), by="", quote="", note="",
        verified_by=verifier, verify_evidence=evidence,
        accept_with_findings=args.accept_with_findings or str(saved.get("accept_with_findings") or ""),
    ))
    for done in (brief_path(path, run, sid), brief_path(path, run, sid, verify=True)):
        done.unlink(missing_ok=True)
    return code


def gate_view(state: dict) -> dict:
    """The fields ask stores, from either a request or a status response."""
    return {
        "gate_id": state["gate_id"],
        "type": state.get("type") or "",
        "risk": state.get("risk") or "",
        "required_assurance": state.get("required_assurance") or "",
        "subject": state.get("subject") or [],
    }


def print_asked(step_id: str, asked: dict, recovered: bool) -> None:
    print(f"GATE {asked['gate_id']} asked ({asked['type']}, {asked['risk']}, needs {asked['required_assurance']})")
    if recovered:
        print("GATE already open; recorded the existing id")
    print(f"GATE record {step_id} PASS. Do not ask for a confirmation")


def remember_gate(path: Path, step_id: str, asked: dict) -> None:
    """Write the gate id under the run lock. The question itself is already open."""

    def hold(run: dict) -> dict:
        if not run or "steps" not in run:
            raise Blocked(f"{path} is empty or unreadable; not overwriting it")
        step = next((s for s in run["steps"] if s["id"] == step_id), None)
        if step is None or step.get("kind") != "human.gate" or not _step_open(run, step):
            raise Blocked(
                f"gate {asked['gate_id']} was asked but {step_id} is no longer the current step; "
                f"idev gate reject {asked['gate_id']}"
            )
        existing = str((step.get("gate") or {}).get("id") or "")
        if existing and existing != asked["gate_id"]:
            raise Blocked(
                f"gate {existing} is still open: "
                f"workflow.py record {step_id} PASS"
            )
        step["gate"] = {
            "id": asked["gate_id"],
            "type": asked.get("type") or "",
            "subject": asked.get("subject") or [],
        }
        return run

    save_run(path, hold)


def cmd_ask(args: argparse.Namespace) -> int:
    """Open the person's question for the current human.gate."""
    if not go_engine():
        raise Blocked("IDEV_ENGINE=python has no gate channel; record PASS")
    path = find_run(args)
    sidecar = path.with_name(f"gate-{args.step}.id")
    prepared: dict = {}

    def prepare(run: dict) -> None:
        if not run or "steps" not in run:
            raise Blocked(f"{path} is empty or unreadable; not overwriting it")
        if run["status"] not in ("running", "blocked"):
            raise Blocked(f"run is {run['status']}; start a new one")
        step = next((s for s in run["steps"] if s["id"] == args.step), None)
        if step is None:
            raise Blocked(f"no step {args.step} in this run")
        if step["kind"] != "human.gate":
            raise Blocked(f"{args.step} is {step['kind']}, not a human.gate; only a gate asks a person")
        if not _step_open(run, step):
            raise Blocked(f"{args.step} is not the current step")
        # A gate with a machine judge does not open a channel: asking would
        # put it in pending, and pending demands a human principal to approve
        # (the Go gate domain's is-human check). The whole point of auto_tiers
        # is that nobody is asked, so the channel stays shut and record AUTO
        # passes it on machine evidence.
        if auto_tiers(step) and auto_check(step):
            raise Blocked(
                f"{args.step} passes on machine checks (record {args.step} AUTO); "
                "an auto gate does not ask a person"
            )
        prepared["prior"] = str((step.get("gate") or {}).get("id") or "")
        prepared["question"] = gate_question(run, path, step)

    # Validate under the lock, then talk to idev after releasing it.
    safeyaml.load_locked(path, prepare)
    prior = str(prepared.get("prior") or "")
    if prior:
        state = idev("gate", "status", prior)
        got = state.get("status")
        if got == "pending":
            raise Blocked(
                f"gate {prior} is still open: "
                f"workflow.py record {args.step} PASS"
            )
        if got == "approved" and state.get("digest_match"):
            raise Blocked(f"gate {prior} is already approved; workflow.py record {args.step} PASS")

    asked = None
    recovered = False
    side_id = ""
    if sidecar.is_file():
        lines = [ln.strip() for ln in sidecar.read_text(encoding="utf-8").splitlines() if ln.strip()]
        side_id = lines[0] if lines else ""
    if side_id:
        try:
            state = idev("gate", "status", side_id)
        except Blocked:
            state = {}
        if state.get("status") == "pending":
            asked = gate_view(state)
            recovered = True
        else:
            sidecar.unlink(missing_ok=True)
    if asked is None:
        try:
            asked = idev(*prepared["question"])
        except Blocked as exc:
            gid = pending_gate_id(str(exc))
            if not gid:
                raise
            state = idev("gate", "status", gid)
            if state.get("status") != "pending":
                raise
            asked = gate_view(state)
            recovered = True
    try:
        remember_gate(path, args.step, asked)
    except Blocked:
        raise
    except BaseException as exc:
        sidecar.write_text(asked["gate_id"] + "\n", encoding="utf-8")
        os.chmod(sidecar, 0o600)
        raise Blocked(
            f"gate {asked['gate_id']} was asked but not saved ({exc}); "
            f"the id is in {sidecar}. ask again to record it"
        ) from exc
    sidecar.unlink(missing_ok=True)
    print_asked(args.step, asked, recovered)
    return 0


def claim_run(path: Path, new_run: dict) -> None:
    """Install new_run as the live run, under the ledger lock.

    Two starts that both looked and both wrote used to leave one run and
    report success twice. The check and the write are the same critical
    section: a running or blocked run is refused, a finished one is moved
    aside, and only then is the new run published.
    """

    def mutate(_existing: dict) -> dict:
        # The reader handed in here turns a broken file into {}.
        # A live run that did not parse is not the same as no run: replacing
        # it would publish a second start over one that is still in progress.
        if path.is_file():
            try:
                loaded = load_yaml(path)
            except Exception as exc:
                raise Blocked(f"{path} is unreadable ({exc}); not replacing it") from exc
            if loaded is None:
                loaded = {}
            elif not isinstance(loaded, dict):
                raise Blocked(f"{path} is not a mapping; not replacing it")
            if loaded.get("status") in ("running", "blocked"):
                raise Blocked(f"run already live at {path}; continue it or abort it")
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            dest = path.with_name(f"run-{stamp}.yaml")
            n = 0
            while dest.exists():
                n += 1
                dest = path.with_name(f"run-{stamp}-{n}.yaml")
            path.rename(dest)
        return new_run

    save_run(path, mutate)


def append_decision(run_path: Path, step: str, fields: dict) -> dict:
    """Record one answer. The same signal on the same attempt is refused.

    The membership check and the append share the ledger lock, so two
    decides cannot both observe 'not answered yet' and both write.
    """
    entry: dict = {}

    def mutate(data: dict) -> dict:
        data = data or {}
        data.setdefault("schema_version", 1)
        items = data.setdefault("decisions", [])
        if not isinstance(items, list) or any(not isinstance(d, dict) for d in items):
            raise Blocked("decisions.yaml decisions must be a list of mappings; fix it before deciding")
        record = latest_delegation(run_path, step)
        signal = fields["signal"]
        if record is not None and signal not in [str(s) for s in (record.get("signals") or [])]:
            raise Blocked(
                f"--signal must be one of the signals of {step}: "
                + ("; ".join(str(s) for s in (record.get("signals") or [])) or "none recorded")
            )
        attempt = safeyaml.as_int((record or {}).get("attempt"), 1)
        prior = next(
            (
                d for d in items
                if str(d.get("step")) == step
                and safeyaml.as_int(d.get("attempt"), 1) == attempt
                and str(d.get("signal")) == signal
            ),
            None,
        )
        if prior:
            raise Blocked(
                f"signal already decided ({prior.get('id')}) for this attempt; "
                "a second answer would contradict the first"
            )
        run = load_yaml(run_path) or {}
        entry.update({
            "id": f"D{len(items) + 1}",
            "run_id": str(run.get("run_id") or ""),
            "step": step,
            "attempt": attempt,
            "signal": signal,
            "question": fields["question"],
            "options": fields.get("options") or "",
            "ai_recommendation": fields.get("recommend") or "",
            "answer": fields["answer"],
            "quote": fields["quote"],
            "at": now(),
        })
        source = str(fields.get("source") or "").strip().lower()
        if source == "auto":
            entry["source"] = "auto"
            entry["overturned"] = False
        items.append(entry)
        return data

    safeyaml.save_locked(decisions_path(run_path), mutate)
    return entry


def cmd_decide(args: argparse.Namespace) -> int:
    """Append a person's answer to a signal. A decision, not a signoff."""
    path = find_run(args)
    run = load_yaml(path) or {}
    steps = {s["id"]: s for s in run.get("steps") or []}
    if args.step not in steps:
        raise Blocked(f"no step {args.step} in this run")
    source = str(getattr(args, "source", "") or "").strip().lower()
    recommend = str(args.recommend or "").strip()
    answer = str(args.answer or "").strip()
    quote = str(args.quote or "").strip()
    all_open = bool(getattr(args, "all_open", False))
    if all_open and source != "auto":
        raise Blocked("--all-open only works with --source auto")
    if source == "auto":
        if not recommend:
            raise Blocked("auto decide needs --recommend")
        if not answer:
            answer = recommend
        elif answer != recommend:
            raise Blocked("auto decide answer must equal --recommend")
        if not quote:
            quote = "auto:recommend"
        elif not quote.startswith("auto:"):
            raise Blocked("auto decide --quote must start with auto:")
    signals: list[str]
    if all_open:
        signals = unanswered(path, args.step)
        if not signals:
            print("SIGNALS none left")
            return 0
    else:
        signals = [str(args.signal or "").strip()]
    if not answer:
        raise Blocked("a decision needs --answer")
    if not is_answer(quote):
        raise Blocked(NUDGE_DECIDE)
    for signal in signals:
        if not signal:
            raise Blocked("a decision needs --signal (or --all-open with open signals)")
        question = str(args.question or "").strip() or ("auto:" + signal)
        entry = append_decision(path, args.step, {
            "signal": signal,
            "question": question,
            "answer": answer,
            "quote": quote,
            "options": args.options.strip(),
            "recommend": recommend,
            "source": source,
        })
        print(f"DECISION {entry['id']} {decisions_path(path)}")
    if source == "auto":
        print("DRIVE source=auto")
        if all_open:
            print("DRIVE_AUTO decided=%d" % len(signals))
    left = unanswered(path, args.step)
    print("SIGNALS none left" if not left else "SIGNALS still open: " + "; ".join(left))
    return 0


def _capture(fn) -> tuple[int, str]:
    import contextlib
    import io
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = fn()
        except Blocked as exc:
            print(f"BLOCKED {exc}", file=err)
            code = 2
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
    return code or 0, out.getvalue() + err.getvalue()


def _record_args(args: argparse.Namespace, step: str, status: str, evidence: str) -> argparse.Namespace:
    rec = argparse.Namespace(**vars(args))
    rec.step = step
    rec.status = status
    rec.evidence = evidence
    rec.by = ""
    rec.quote = ""
    rec.note = ""
    rec.verified_by = ""
    rec.verify_evidence = ""
    rec.accept_with_findings = ""
    rec.new_session = False  # a drive-internal record is not a fresh session
    return rec


_ASSESS = re.compile(
    r"^FANOUT_ASSESS\s+\S+\s+.*?--feature\s+(\S+)\s+--activity\s+(\S+)\s*$",
    re.M,
)


def _named(args: argparse.Namespace, step: str, shard: str = "") -> argparse.Namespace:
    rec = argparse.Namespace(**vars(args))
    rec.step = step
    rec.shard = shard
    return rec


def _open_shards(result: dict) -> list[dict]:
    pending = {str(item) for item in (result.get("pending_ids") or [])}
    return [
        row for row in result.get("shards") or []
        if isinstance(row, dict) and str(row.get("id") or "")
        and (not pending or str(row.get("id")) in pending)
    ]


def _brief_shards(args: argparse.Namespace, step_id: str, result: dict) -> tuple[int, str]:
    """Print one brief per shard that still needs an agent. Do not spawn it."""
    chunks: list[str] = []
    for row in _open_shards(result):
        sid = str(row["id"])
        code, out = _capture(lambda sid=sid: cmd_step(_named(args, step_id, sid)))
        chunks.append(out)
        if code != 0:
            return code, "".join(chunks)
    return 0, "".join(chunks)


def _agent_head(text: str) -> str:
    return "\n".join(
        line for line in text.splitlines()
        if line.startswith("NEXT ") or line.startswith("DELEGATE ")
    )


def _prep_log(args: argparse.Namespace, activity: str) -> Path | None:
    try:
        path = find_run(args)
    except (Blocked, SystemExit):
        return None
    if path.name != "run.yaml":
        return None
    return path.parent / f"prep-{activity}.log"


def _auto_prep(args: argparse.Namespace, activity: str, lines: list[str]):
    """Run kernel-script prep. None means the conductor still runs the lines."""
    import prep_run
    if not lines or any(prep_run.kernel_argv(line) is None for line in lines):
        return None
    dest = _prep_log(args, activity)
    if dest is None:
        return None
    return prep_run.run_all(lines, dest)


def _with_prep(args: argparse.Namespace, log: str) -> argparse.Namespace:
    rec = argparse.Namespace(**vars(args))
    rec.prep_log = log
    return rec


def _finish_fanout(args: argparse.Namespace, result: dict, text: str) -> tuple[int, str]:
    """Brief the shards after a kernel-script prep. Leave every other prep printed."""
    import drive_run
    import fanout
    step = drive_run.parse_next(text) or {}
    rendered = fanout.render(result, str(getattr(args, "feature", "") or "")) + "\n"
    prep = [str(line) for line in (result.get("prep") or []) if str(line).strip()]
    ran = _auto_prep(args, str(result.get("activity") or ""), prep) if prep else (0, "")
    if ran is None:
        return 0, _agent_head(text) + "\n" + rendered
    code, log = ran
    if prep and code not in (0, 1):
        return 1, rendered + f"PREP exit={code} log={log}\n"
    held = _with_prep(args, log) if log else args
    brief_code, out = _brief_shards(held, str(step.get("id") or ""), result)
    note = f"PREP exit={code} log={log}\n" if log else ""
    return brief_code, rendered + note + out


def _handoff_assess(args: argparse.Namespace, step_id: str, feature: str, activity: str, text: str):
    """Run the assess next already printed. SERIAL then prints the one brief."""
    import fanout
    repo = (session_repo(args.repo) or Path.cwd()).resolve()
    try:
        result = fanout.assess(feature, activity, repo)
    except ValueError as exc:
        return 2, f"BLOCKED {exc}\n"
    fanout.write_manifest(feature, result, repo)
    rendered = fanout.render(result, feature) + "\n"
    if result.get("resume") == "merge":
        code, out = _capture(lambda: fanout.merge(feature, activity, repo))
        return code, rendered + out
    if result.get("decision") != "SERIAL":
        return _finish_fanout(args, result, text)
    code, out = _capture(lambda: cmd_step(_named(args, step_id)))
    return code, rendered + out


def _handoff_one(args: argparse.Namespace, text: str) -> tuple[int, str]:
    """Prepare one agent step. Do not spawn it."""
    import drive_run
    step = drive_run.parse_next(text)
    if step is None:
        return 0, text
    hit = _ASSESS.search(text)
    if hit is None:
        return _capture(lambda: cmd_step(_named(args, step["id"])))
    return _handoff_assess(args, step["id"], hit.group(1), hit.group(2), text)


def _wave_blocks(text: str) -> list[str]:
    blocks, body = [], []
    for line in text.splitlines():
        if line == "---":
            blocks.append("\n".join(body))
            body = []
            continue
        if line.startswith(("PARALLEL ", "DIGEST ", "PROGRESS ")):
            continue
        body.append(line)
    blocks.append("\n".join(body))
    return [block for block in blocks if "NEXT " in block]


def _handoff_wave(args: argparse.Namespace, text: str) -> tuple[int, str]:
    """Prepare every agent in the open wave. Do not spawn them."""
    head = next((line for line in text.splitlines() if line.startswith("PARALLEL ")), "PARALLEL")
    chunks = [head + "\n"]
    for block in _wave_blocks(text):
        if "DELEGATE idev-" not in block:
            chunks.append(block + "\n")
            continue
        code, out = _handoff_one(args, block)
        chunks.append(out)
        if code != 0:
            return code, "".join(chunks)
    return 0, "".join(chunks)


def _handoff(args: argparse.Namespace, text: str) -> tuple[int, str]:
    if text.startswith("PARALLEL ") or "\nPARALLEL " in text:
        return _handoff_wave(args, text)
    return _handoff_one(args, text)


def cmd_drive(args: argparse.Namespace) -> int:
    import drive_run
    path = find_run(args)
    run = load_yaml(path) or {}
    repo = session_repo(args.repo) or Path.cwd()
    return drive_run.drive(repo.resolve(), ticket_of(path), {
        "feature": str(run.get("feature") or args.feature or ""),
        "workflow_id": str(run.get("workflow_id") or ""),
        "load": lambda: load_yaml(path) or {},
        "show_next": lambda: _capture(lambda: cmd_next(args)),
        "record": lambda step, status, evidence: _capture(
            lambda: cmd_record(_record_args(args, step, status, evidence))
        ),
        "handoff": lambda text: _handoff(args, text),
    })


def cmd_abort(args: argparse.Namespace) -> int:
    path = find_run(args)
    held: list = []
    saved: dict = {}

    def mutate(run: dict) -> dict:
        if not run or "steps" not in run:
            raise Blocked(f"{path} is empty or unreadable; not overwriting it")
        run["status"] = "aborted"
        run.setdefault("revisions", []).append({"at": now(), "note": f"aborted: {args.note}"})
        held.extend(live_tokens(run))
        saved["run"] = run
        return run

    save_run(path, mutate)
    write_report(path, saved["run"])
    print(f"RUN ABORTED {path}")
    release_kept(path, held)
    return 0


def main(argv: list[str] | None = None) -> int:
    ensure_python_engine_allowed()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", default="", help="session checkout (default: cwd)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def locate(p: argparse.ArgumentParser) -> None:
        p.add_argument("--feature", default="")
        p.add_argument("--run", default="")

    p = sub.add_parser("resolve")
    p.add_argument("workflow")
    p.set_defaults(func=cmd_resolve)
    p = sub.add_parser("start")
    p.add_argument("workflow")
    p.add_argument("--feature", default="")
    p.add_argument("--param", action="append")
    p.set_defaults(func=cmd_start)
    for name, func in (("next", cmd_next), ("status", cmd_status)):
        p = sub.add_parser(name)
        locate(p)
        p.set_defaults(func=func)
    p = sub.add_parser("param")
    p.add_argument("item")
    locate(p)
    p.set_defaults(func=cmd_param)
    p = sub.add_parser("ask")
    p.add_argument("step")
    locate(p)
    p.set_defaults(func=cmd_ask)
    p = sub.add_parser("delegate")
    p.add_argument("step", nargs="?")
    p.add_argument("--open", action="store_true", help="delegate every open agent step in the current wave")
    p.add_argument("--shard", default="", help="fanout shard id; the verify lease covers only that shard's writes")
    p.add_argument(
        "--verify", action="store_true",
        help="take the independent-verify lease for this step's registry verifier (E3.2)",
    )
    locate(p)
    p.set_defaults(func=cmd_delegate)
    p = sub.add_parser("record")
    p.add_argument("step")
    p.add_argument("status")
    p.add_argument("--evidence", default="")
    p.add_argument("--by", default="")
    p.add_argument("--quote", default="")
    p.add_argument("--note", default="")
    p.add_argument("--verified-by", default="")
    p.add_argument("--verify-evidence", default="")
    p.add_argument(
        "--accept-with-findings", default="",
        help="PASS although the delegation fails machine checks; the reason goes to the audit chain",
    )
    p.add_argument(
        "--new-session", action="store_true",
        help="digest a pending stage handoff: the first record of a fresh session (session-context printed RESUME). The stage flip stays recorded; only the demand for a new session is settled",
    )
    locate(p)
    p.set_defaults(func=cmd_record)
    p = sub.add_parser("step", help="delegate a step and print the brief the machine filled")
    p.add_argument("step")
    p.add_argument("--shard", default="", help="fanout shard id; the brief and the lease cover only that shard")
    p.add_argument("--prep-log", dest="prep_log", default="",
                   help="PREP run log (e.g. coding-scan output) to attach to the brief's 扫描: line")
    locate(p)
    p.set_defaults(func=cmd_step)
    p = sub.add_parser("land", help="take an agent's report: record it, then the verifier's turn or the step's record")
    p.add_argument("step")
    p.add_argument("--shard", default="", help="record this shard only; the step is recorded once after merge")
    p.add_argument("--report", default="-", help="the agent's report: - for stdin (default) or a file")
    p.add_argument(
        "--accept-with-findings", default="",
        help="go on although the writer's report fails machine checks; the reason goes to the audit chain",
    )
    locate(p)
    p.set_defaults(func=cmd_land)
    p = sub.add_parser("decide")
    p.add_argument("step")
    p.add_argument("--signal", default="")
    p.add_argument("--question", default="")
    p.add_argument("--answer", default="")
    p.add_argument("--quote", default="")
    p.add_argument("--options", default="")
    p.add_argument("--recommend", default="")
    p.add_argument(
        "--source", default="",
        help="auto = drive-mode adopted the recommendation; quote must be auto:…",
    )
    p.add_argument(
        "--all-open", action="store_true",
        help="with --source auto: decide every unanswered signal on this step with the same recommend",
    )
    locate(p)
    p.set_defaults(func=cmd_decide)
    p = sub.add_parser("abort")
    p.add_argument("--note", required=True)
    locate(p)
    p.set_defaults(func=cmd_abort)
    p = sub.add_parser("drive", help="run conductor-owned steps until an agent or a person")
    locate(p)
    p.set_defaults(func=cmd_drive)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Blocked as exc:
        print(f"BLOCKED {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
