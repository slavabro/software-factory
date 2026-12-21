"""Where a run may start: the one owner of which executor carries a flow, and the one place a run begins.

A flow's `runs_in` says where it may run; a flow that says nothing takes the project's `[sdlc] runs_in`. Every
starter (`factory sdlc run start`, the engine's `flow_start`, and the faces that preview one) asks `check` and begins
through `begin`, so no starter has its own idea of it (docs/factory-sdlc.md, "Where a run executes")."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from . import runlog, sdlc, targets
from .config import Config

START_COMMANDS = {
    "session": "factory sdlc run start {process} (a Claude session: /factory:run {process})",
    "engine": "factory engine flow run --repo REPO --process {process} (or the Desk's Run once now, factory task run)",
}


class StartRefused(ValueError):
    """A run that may not start here, in words: what is wrong and what to run instead."""


def allowed(cfg: Config, process: Mapping[str, Any]) -> list[str]:
    """The executors that may carry the flow: its own `runs_in`, else the project's default."""
    own = process.get("runs_in")
    return list(own) if own else list(cfg.sdlc.runs_in)


def refusal(cfg: Config, process: Mapping[str, Any], process_id: str, executor: str) -> str:
    """Why `executor` may not carry the flow, in words naming the command that starts it where it may run; "" when it may."""
    where = allowed(cfg, process)
    if executor in where:
        return ""
    if not where:
        return f"flow `{process_id}` runs nowhere: `runs_in` is empty and [sdlc] runs_in gives no default"
    commands = "; ".join(START_COMMANDS[x].format(process=process_id) for x in where if x in START_COMMANDS)
    return f"flow `{process_id}` doesn't run in the {executor} (runs_in: {', '.join(where)}); start it with {commands}"


def check(project: sdlc.Project, process_id: str, executor: str, target: str, subject: str,
          kinds: tuple[str, ...] = targets.BY_HAND) -> str:
    """Every check a start passes, in the order a person meets them: the flow exists, the executor may carry it, the
    flow takes the subject, the project has what its blocks need. "" when the run may start; else the reason."""
    process = project.processes.get(process_id)
    if process is None:
        return f"no flow `{process_id}`"
    if said := refusal(project.cfg, process, process_id, executor):
        return said
    try:
        targets.check(project.cfg, process, process_id, target, subject, kinds)
    except targets.TargetError as e:
        return str(e)
    if unmet := sdlc.unmet_needs(project, process_id):
        return f"{process_id} cannot start here: " + "; ".join(unmet)
    broken = [*(p for _, p in sdlc.landing_problems(project, process_id)),
              *sdlc.step_input_problems(sdlc.process_steps(project, process_id, process)["steps"], project)]
    if broken:
        return f"{process_id} cannot start here ({project.paths[process_id]}): " + "; ".join(broken)
    return ""


def begin(project: sdlc.Project, process_id: str, executor: str, *, target: str = targets.PROJECT.key,
          subject: str = "", kinds: tuple[str, ...] = targets.BY_HAND, **fields: Any) -> runlog.Run:
    """Check, then insert the run: the only way a run starts. `fields` are `runlog.start`'s (who, person, session,
    billing, data, trigger, workflow, ...); `executor` is never one of them. Raises StartRefused, or runlog.Busy when
    the subject has an open run."""
    if said := check(project, process_id, executor, target, subject, kinds):
        raise StartRefused(said)
    return runlog.start(project.cfg.project, fields.pop("root", ""), process_id, target=target, subject=subject,
                        executor=executor, parallel=bool(project.processes[process_id].get("parallel")), **fields)
