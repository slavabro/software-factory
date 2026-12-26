"""A pipeline's jobs as stages, left to right, for any CI system.

A CI system makes a job ready when every job it needs has finished, so jobs that became ready together form one
stage, and the stages' order is the order they became ready in. That holds for any graph of `needs`, without reading
the workflow files (which only some systems keep in the repo, each in its own format). A job made ready after a job
of the stage before it finished may need that job: it starts the next stage. One made ready while every job of the
stage was still unfinished cannot need any of them: it shares the stage. Causes, not a tolerance in seconds.
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import Job, State


@dataclass(frozen=True)
class Stage:
    jobs: tuple[Job, ...]
    gate: bool = False  # the stage is the project's gate job (merge and deploy wait for it)

    @property
    def state(self) -> State:
        return rollup([j.state for j in self.jobs])


def rollup(states: list[State]) -> State:
    """One state for several: failed over running over queued over cancelled over passed; skipped only when all are."""
    for s in (State.FAILED, State.RUNNING, State.QUEUED, State.CANCELLED, State.PASSED):
        if s in states:
            return s
    return State.SKIPPED


def stages(jobs: tuple[Job, ...] | list[Job], gate: str = "") -> list[Stage]:
    ordered = sorted(jobs, key=lambda j: (j.created is None, j.created or 0.0, j.name))
    groups: list[list[Job]] = []
    for job in ordered:
        done = [j.finished for j in groups[-1] if j.finished is not None] if groups else []
        if job.created is None or not groups or groups[-1][-1].created is None or (done and job.created >= min(done)):
            groups.append([job])
        else:
            groups[-1].append(job)
    out: list[Stage] = []
    for group in groups:
        gated = [j for j in group if gate and j.name == gate]
        rest = tuple(j for j in group if j not in gated)
        if rest:
            out.append(Stage(rest))
        if gated:
            out.append(Stage(tuple(gated), gate=True))
    return out
