"""Does a run work here? `factory doctor` answers before a ticket spends an hour finding out. Standard library only.

The doctor is a flow, like any other (`plugins/factory/sdlc/flows/doctor.json`, the catalog action `project.doctor`): its
checks are steps made of blocks, so a project adds one, removes one or schedules the whole by a flow of its own
(`factory sdlc new doctor --from doctor`), and the Desk offers it as a button. Every check goes on after a failure, and
the last step ends failed when any did, so the run's own result is the project's health:

    gate      the project's own verification (`[verify] commands` and the tiers a change touches), `factory:verify`
    commands  every flow's own commands are found in the run's environment, `factory:check-commands`
    flows     every process, block and hook is valid (`factory sdlc check`), `factory:check-flows`
    sandbox   the agent's safety box does what the config says (`factory agent probe`), `factory:probe-sandbox`
    report    the verdict, in words, for every check before it, `factory:health-report`

This module is the session driver: it prepares a scratch worktree off the default branch exactly as a run prepares it
(`runner.prepare_worktree`: the repo's setup and its shared environments), then runs the project's `doctor` flow in it,
step by step, with the same functions the engine uses (`flow.advance`, `flow.execute`). Run it after changing
`.factory.toml`, the pinned factory, a machine, or the client's version, and before the first ticket of a new project;
`--ref` checks a branch before it merges. A flow of the engine does the same on a schedule.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from . import bindings, flow, runenv, runlog, runner, sdlc, starts
from . import config as config_mod

ACTION = "project.doctor"  # the catalog action it is: the flow it runs is the project's binding, else the catalog's
REPORT_BLOCK = "factory:health-report"  # the step that says the verdict: not itself one of the checks
WORDS = {"ok": "passes", "failed": "FAILS", "skipped": "skipped"}


def _seconds(row: runlog.StepRow) -> float:
    started, ended = runlog.parse_ts(row.begun), runlog.parse_ts(row.ended)
    return round((ended - started).total_seconds(), 1) if started and ended else 0.0


def line(name: str, word: str, seconds: float, why: str = "", width: int = 44) -> str:
    return f"{name.ljust(width)}  {word.ljust(8)}  {seconds:>7}" + (f"   {why}" if why else "")


def checks(project: sdlc.Project, run: runlog.Run) -> list[dict[str, Any]]:
    """Each check of the run, in order, for a person: its name, verdict in words, seconds and the line that says why."""
    entries = {e["id"]: e for e in flow.plan(project, run.process)}
    notes = {o["seq"]: o["note"] for o in runlog.outputs(run.id)}
    found = []
    for row in run.steps:
        entry = entries.get(row.step)
        if entry is None or entry["block"] == REPORT_BLOCK:
            continue
        found.append({"step": row.step, "name": entry["name"], "result": row.result or "", "seconds": _seconds(row),
                      "why": notes.get(row.seq, "") if row.result == "failed" else ""})
    return found


def table(found: list[dict[str, Any]]) -> str:
    """The checks as a table, in words: no colour carries a verdict."""
    width = max((len(c["name"]) for c in found), default=5)
    out = [f"{'check'.ljust(width)}  verdict   seconds"]
    out += [line(c["name"], WORDS.get(c["result"], "did not finish"), c["seconds"], c["why"], width) for c in found]
    ran = [c for c in found if c["result"] != "skipped"]
    failed = [c for c in ran if c["result"] == "failed"]
    skipped = f" ({len(found) - len(ran)} skipped)" if len(ran) < len(found) else ""
    out.append((f"{len(failed)} of {len(ran)} failed" if failed else f"all {len(ran)} pass") + skipped)
    return "\n".join(out)


def report(cfg: config_mod.Config, run_id: str, out: Callable[[str], None] = print) -> int:
    """`factory doctor report RUN`: the health verdict step. 1 when any check of the run failed."""
    project = sdlc.load(cfg)
    run = runlog.get(run_id)
    if run is None:
        out(f"factory doctor: no run `{run_id}`")
        return 1
    found = checks(project, run)
    out(table(found))
    return 1 if any(c["result"] == "failed" for c in found) else 0


def _shim(folder: Path) -> Path:
    """A `factory` on PATH that is this very code, so every step of the flow runs the version the doctor runs."""
    folder.mkdir(parents=True, exist_ok=True)
    shim = folder / "factory"
    code = Path(__file__).resolve().parents[1]
    shim.write_text(f'#!/bin/sh\nFACTORY_CODE="{code}" FACTORY_PYTHON="{sys.executable}" '
                    f'exec sh "{code / "launch"}" sfactory "$@"\n')
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return folder


def run(cfg: config_mod.Config, agent: bool = True, model: str = "", keep: bool = False,
        out: Callable[[str], None] = print, ref: str = "") -> int:
    """Prepare a scratch worktree like a run and run the project's doctor flow in it; 0 when every check passes.
    `ref`: a branch or commit to check instead of the default branch (a change to the config, before it merges)."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tmp = Path(tempfile.mkdtemp(prefix="factory-doctor-"))
    tree, branch = tmp / "tree", f"factory/doctor-{stamp}"
    old_path = os.environ.get("PATH", "")
    try:
        env = runenv.start(cfg, tree, f"doctor-{stamp}", branch)
        started = time.monotonic()
        if ref:
            subprocess.run(["git", "fetch", "-q", "origin", ref.removeprefix("origin/")], cwd=cfg.root, capture_output=True)
        with open(tmp / "prepare.log", "w") as log:
            code, wcfg = runner.prepare_worktree(cfg, tree, branch, env, log, ref=ref)
        seconds = round(time.monotonic() - started, 1)
        name = "prepare the worktree and its environments"
        if code or wcfg is None:
            why = flow.cause_line((tmp / "prepare.log").read_text().splitlines())
            out(line(name, "FAILS", seconds, f"code {code}: {why}"))
            out("")
            out("1 of 1 failed: nothing else can run in a worktree that does not prepare")
            return 1
        out(line(name, "passes", seconds))
        project = sdlc.load(wcfg)
        process, why = bindings.resolve(bindings.load(wcfg), ACTION, "", project.catalog.actions.get(ACTION, {}))
        entries = flow.plan(project, process) if process in project.processes else []
        if not entries:
            out(f"factory doctor: {why or f'the project has no `{process}` flow'}")
            return 1
        if loud := [e["id"] for e in entries if e["kind"] != "script"]:
            out(f"factory doctor: the {process} flow runs script steps only here ({', '.join(loud)} is not one)")
            return 1
        os.environ["PATH"] = f"{_shim(tmp / 'bin')}{os.pathsep}{old_path}"
        data = {"sandbox": "yes", **({"model": model} if model else {})} if agent else {}
        try:
            run_ = starts.begin(project, process, "session", root=str(tree), data=data)
        except (starts.StartRefused, runlog.Busy) as e:
            out(f"factory doctor: {e}")
            return 1
        while True:
            nxt = flow.advance(project, runlog.get(run_.id))
            if nxt["state"] == "done":
                break
            entry = nxt["step"]
            if entry["block"] == REPORT_BLOCK:
                flow.execute(project, run_.id, entry["id"])
                continue
            done = flow.execute(project, run_.id, entry["id"])
            row = runlog.get(run_.id).steps[-1]
            out(line(entry["name"], WORDS.get(row.result or "", "?"), _seconds(row),
                     "" if done["ok"] else done["outputs"]["note"]))
        final = runlog.get(run_.id)
        out("")
        out(table(checks(project, final)))
        return 0 if final.result == "ok" else 1
    finally:
        os.environ["PATH"] = old_path
        if not keep:
            subprocess.run(["git", "worktree", "remove", "--force", str(tree)], cwd=cfg.root, capture_output=True)
            subprocess.run(["git", "worktree", "prune"], cwd=cfg.root, capture_output=True)
            subprocess.run(["git", "branch", "-D", branch], cwd=cfg.root, capture_output=True)
            shutil.rmtree(tmp, ignore_errors=True)
