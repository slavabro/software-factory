"""What the dispatch blocks run (`factory dispatch look|start`), inside a flow run. They read the project as merged
and write their files; `start` leaves `starts` in the step's result for the engine to hand over."""

from __future__ import annotations

import dataclasses
import json
import os
import sys
from collections.abc import Mapping
from itertools import takewhile
from pathlib import Path
from typing import Any

from . import board, brief, config as config_mod, delivery, dispatch, engine, flow, runlog

@dataclasses.dataclass(frozen=True)
class For:
    """Whom a dispatch step reads for: its run, or, read at the trigger before any run is recorded (flow.read_at_trigger,
    an event's or a schedule's start: never a person's), the project and flow its environment names."""

    project: str
    process: str
    run: runlog.Run | None

    @property
    def manual(self) -> bool:
        return self.run is not None and self.run.trigger == "manual"


def reading_for(env: Mapping[str, str]) -> For:
    run = runlog.get(env.get("FACTORY_RUN", ""))
    if run is not None:
        return For(run.project, run.process, run)
    if env.get("FACTORY_PROJECT") and env.get("FACTORY_PROCESS"):
        return For(env["FACTORY_PROJECT"], env["FACTORY_PROCESS"], None)
    raise dispatch.DispatchError("a dispatch step runs inside a flow run (no FACTORY_RUN)")


def read(env: Mapping[str, str], cwd: Path) -> dispatch.Queue:
    who = reading_for(env)
    run_id = who.run.id if who.run else ""
    root = engine.checkout_of(who.project, cwd)
    cfg = config_mod.governing(root, who.project, run_id)
    with flow.at_ref(root, config_mod.governing_ref(root, cfg.default_branch, run_id)) as project:
        project.cfg.project = who.project  # a worktree of a repo with no forge is named after its own folder
        return dispatch.of_project(project, runlog.open_runs(), brief.waiting_runs(),
                                   int(engine.settings().get("max_parallel", 1)))


def _result(env: Mapping[str, str], body: Mapping[str, Any]) -> None:
    Path(env["FACTORY_RESULT"]).write_text(json.dumps(body))


def _open_prs(root: Path) -> tuple[int, ...] | None:
    try:
        return tuple(sorted(number for _, number in delivery.open_heads(root, "gh")))
    except (delivery.DeliveryError, OSError, ValueError):
        return None


def _unchanged(who: For, queue: Mapping[str, Any]) -> bool:
    """The last triage ended ok on the same queue, and every task it chose has left it: the agent is asked again only
    when the queue changes (a task approved, done or dropped, a place freed, a pull request opened or closed), never
    because time passed. A choice that did not start (a place taken meanwhile, the schedule paused) is tried once
    more. A run a person started always asks."""
    if who.manual:
        return False
    own = who.run.id if who.run else ""
    triaged = (p for p in runlog.each(who.project, process=who.process)  # newest first, read as walked
               if p.id != own and p.ended and dispatch.kept(p, "triage.json") is not None)
    alike = list(takewhile(lambda p: p.result == "ok" and dispatch.same(queue, dispatch.kept(p, "queue.json") or {}), triaged))
    if not alike:
        return False
    chosen = {s["task"].lstrip("#") for s in dispatch.kept(alike[0], "triage.json")["starts"]}
    return len(alike) > 1 or not chosen & {c["key"] for c in queue["ready"]}


def look(env: Mapping[str, str], cwd: Path) -> str:
    """queue.json, and the outcome `idle` when nothing can start or nothing changed since the last triage."""
    try:
        now = read(env, cwd)
    except board.BoardError as e:
        now, said = dispatch.Queue((), (), 0, 0, 0), str(e)
    else:
        said = (f"{len(now.ready)} ready, {len(now.held)} held, {now.free} free of {now.max_parallel}"
                if now.ready or now.held else "nothing is approved")
    idle = not (now.ready and now.free)
    who = reading_for(env)
    if not idle:
        now = dataclasses.replace(now, prs=_open_prs(engine.checkout_of(who.project, cwd)))
    body = json.loads(json.dumps(dataclasses.asdict(now)))  # as the file holds it
    if not idle and _unchanged(who, body):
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
