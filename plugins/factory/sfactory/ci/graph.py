"""A pipeline's jobs as stages, left to right, for any CI system.

A CI system makes a job ready when every job it needs has finished, so jobs that became ready together form one
stage, and the stages' order is the order they became ready in. That holds for any graph of `needs`, without reading
the workflow files (which only some systems keep in the repo, each in its own format). Jobs ready within `GAP`
seconds of each other share a stage: one finishing job releases its dependants a moment apart.
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import Job, State

GAP = 4.0  # seconds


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
    last: float | None = None
    for job in ordered:
        if job.created is None or last is None or job.created - last > GAP or not groups:
            groups.append([job])
        else:
            groups[-1].append(job)
        if job.created is not None:
            last = job.created
    out: list[Stage] = []
    for group in groups:
        gated = [j for j in group if gate and j.name == gate]
        rest = tuple(j for j in group if j not in gated)
        if rest:
            out.append(Stage(rest))
        if gated:
            out.append(Stage(tuple(gated), gate=True))
    return out


def waited_most(jobs: tuple[Job, ...], now: float) -> Job | None:
    """The job that waited longest for a runner (None when none waited a minute)."""
    best = max(jobs, key=lambda j: j.waited(now) or 0.0, default=None)
    return best if best is not None and (best.waited(now) or 0.0) >= 60 else None
