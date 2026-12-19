"""What the dispatch blocks run (`factory dispatch look|start`), inside a flow run. They read the project as merged
and write their files; `start` leaves `starts` in the step's result for the engine to hand over."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import os
import sys
from collections.abc import Mapping
from itertools import takewhile
from pathlib import Path
from typing import Any

from . import board, brief, config as config_mod, delivery, dispatch, engine, flow, runlog

RECHECK = dt.timedelta(hours=1)  # an unchanged queue is put to the agent again after this


def read(env: Mapping[str, str], cwd: Path) -> dispatch.Queue:
    run = runlog.get(env.get("FACTORY_RUN", ""))
    if run is None:
        raise dispatch.DispatchError("a dispatch step runs inside a flow run (no FACTORY_RUN)")
    root = engine.checkout_of(run.project, cwd)
    cfg = config_mod.governing(root, run.project, run.id)
    with flow.at_ref(root, config_mod.governing_ref(root, cfg.default_branch, run.id)) as project:
        project.cfg.project = run.project  # a worktree of a repo with no forge is named after its own folder
        return dispatch.of_project(project, runlog.open_runs(), {i["run"] for i in brief.waiting()},
                                   int(engine.settings().get("max_parallel", 1)))


def _result(env: Mapping[str, str], body: Mapping[str, Any]) -> None:
    Path(env["FACTORY_RESULT"]).write_text(json.dumps(body))


def _open_prs(root: Path) -> tuple[int, ...] | None:
    try:
        return tuple(sorted(number for _, number in delivery.open_heads(root, "gh")))
    except (delivery.DeliveryError, OSError, ValueError):
        return None


def _unchanged(run: runlog.Run, queue: Mapping[str, Any], at: dt.datetime) -> bool:
    """The last triage, less than RECHECK ago, ended ok on the same queue, and every task it chose has left it. A
    choice that did not start (a slot taken meanwhile, the schedule paused) is tried once more, then hourly. A run a
    person started always asks."""
    if run.trigger == "manual":
        return False
    triaged = [p for p in reversed(runlog.runs(run.project, run.process, at - RECHECK))
               if p.id != run.id and p.ended and dispatch.kept(p, "triage.json") is not None]
    alike = list(takewhile(lambda p: p.result == "ok" and dispatch.same(queue, dispatch.kept(p, "queue.json") or {}), triaged))
    if not alike:
        return False
    chosen = {s["task"].lstrip("#") for s in dispatch.kept(alike[0], "triage.json")["starts"]}
    return len(alike) > 1 or not chosen & {c["key"] for c in queue["ready"]}


def look(env: Mapping[str, str], cwd: Path, at: dt.datetime | None = None) -> str:
    """queue.json, and the outcome `idle` when nothing can start or nothing changed since the last triage. `at`: the time it
    is (the clock's, unless a test says)."""
    try:
        now = read(env, cwd)
    except board.BoardError as e:
        now, said = dispatch.Queue((), (), 0, 0, 0), str(e)
    else:
        said = (f"{len(now.ready)} ready, {len(now.held)} held, {now.free} free of {now.max_parallel}"
                if now.ready or now.held else "nothing is approved")
    idle = not (now.ready and now.free)
    run = runlog.get(env["FACTORY_RUN"])
    assert run is not None  # `read` found it
    if not idle:
        now = dataclasses.replace(now, prs=_open_prs(engine.checkout_of(run.project, cwd)))
    body = json.loads(json.dumps(dataclasses.asdict(now)))  # as the file holds it
    if not idle and _unchanged(run, body, at or dt.datetime.now(dt.timezone.utc)):
        idle, said = True, f"{said}; unchanged since the last triage"
    Path(env["FACTORY_OUT"], "queue.json").write_text(json.dumps(body, indent=1))
    _result(env, {"summary": said, "outcome": "idle" if idle else ""})
    return said


def start(env: Mapping[str, str], cwd: Path) -> str:
    """The triage checked against the queue as it is now; what holds is handed over."""
    try:
        triage = json.loads(Path(env["FACTORY_IN_TRIAGE"]).read_text())
    except (OSError, ValueError) as e:
        raise dispatch.DispatchError(f"triage.json: {e}") from None
    starts, refused = dispatch.check(triage, read(env, cwd))
    said = "; ".join([*(f"{s['subject']} → {s['flow']} ({s['level']})" for s in starts),
                      *(f"{key}: {why}" for key, why in refused.items())]) or "nothing chosen"
    Path(env["FACTORY_OUT"], "refused.json").write_text(json.dumps(refused))  # the Backlog says why (passed_over)
    _result(env, {"summary": said, "starts": starts})
    return said


COMMANDS = {"look": look, "start": start}


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in COMMANDS:
        print(f"factory dispatch: one of {', '.join(COMMANDS)}", file=sys.stderr)
        return 2
    try:
        print(COMMANDS[argv[0]](os.environ, Path.cwd()))
    except (dispatch.DispatchError, board.BoardError, config_mod.ConfigError, flow.FlowError, LookupError) as e:
        print(f"factory dispatch {argv[0]}: {e}", file=sys.stderr)
        return 1
    return 0
