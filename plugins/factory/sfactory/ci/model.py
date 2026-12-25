"""What the factory knows about a project's CI, in words that hold for any CI system (docs/designs/ci.md).

A provider (GitHub Actions today) reads its own API into these types; everything above the provider — the routing
policy, the stuck rules, the pipeline graph, the CLI and the Desk — reads only these.

- A **target** is a place jobs can run: a CI system's own hosted runners, or a pool of the project's own machines.
- A **pipeline** is one run of one workflow on one commit; its **jobs** are what ran, where, and for how long.
- A **runner** is one machine (or container) of a pool, as the CI system sees it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum


class Kind(StrEnum):
    HOSTED = "hosted"  # the CI system's own runners (cost minutes; no machine of ours)
    POOL = "pool"  # runners on the project's own machines, found by a label

    @property
    def words(self) -> str:
        """The kind as a person names it."""
        return {"hosted": "the CI system's runners", "pool": "your own runners"}[self.value]


class State(StrEnum):
    """A job's or a pipeline's state, normalised across CI systems."""

    QUEUED = "queued"  # waiting for a runner
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"  # its condition was false, or a job it needs failed

    @property
    def finished(self) -> bool:
        return self in (State.PASSED, State.FAILED, State.CANCELLED, State.SKIPPED)


@dataclass(frozen=True)
class Target:
    """A place jobs run. `light` and `heavy` are the labels a job asks for (single-threaded and multi-threaded jobs);
    on a pool both are the pool's label."""

    name: str
    kind: Kind
    light: tuple[str, ...]
    heavy: tuple[str, ...]
    label: str = ""  # a pool's label: its runners carry it

    def runs_on(self, weight: str) -> list[str] | str:
        """The value a job's `runs-on` gets: one label as a string, several as a list."""
        labels = self.light if weight == "light" else self.heavy
        return labels[0] if len(labels) == 1 else list(labels)


@dataclass(frozen=True)
class Health:
    """Whether a target can take jobs now, and why in words."""

    target: str
    ok: bool
    why: str
    online: int = 0  # a pool's runners online
    busy: int = 0
    refused: bool = False  # down because the CI system refuses to start jobs (billing): waiting does not bring it back, so CI moves at once


@dataclass(frozen=True)
class Runner:
    name: str
    online: bool
    busy: bool
    labels: tuple[str, ...]


@dataclass(frozen=True)
class Job:
    id: str
    name: str
    state: State
    created: float | None  # when it became ready to run (the jobs it needs had finished)
    started: float | None
    finished: float | None
    labels: tuple[str, ...] = ()  # what it asked for
    runner: str = ""  # the runner that took it ("" when none did)
    url: str = ""
    refused: str = ""  # the CI system would not start it, in its words (billing, a lost runner)

    def waited(self, now: float) -> float | None:
        """Seconds from ready to started (to now while it still waits); None for a job that never queued."""
        if self.created is None or self.state is State.SKIPPED:
            return None
        end = self.started if self.started is not None else (now if self.state is State.QUEUED else None)
        return None if end is None else max(0.0, end - self.created)

    def took(self, now: float) -> float | None:
        if self.started is None or self.state is State.SKIPPED:
            return None
        end = self.finished if self.finished is not None else now
        return max(0.0, end - self.started)


@dataclass(frozen=True)
class Pipeline:
    id: str
    workflow: str
    state: State
    branch: str
    commit: str
    event: str  # push, pull_request, schedule, …
    title: str
    created: float | None
    updated: float | None
    url: str = ""
    attempt: int = 1
    jobs: tuple[Job, ...] | None = None  # None: not read (a list shows jobs only for the pipelines it reads)

    def took(self) -> float | None:
        if self.created is None or self.updated is None:
            return None
        return max(0.0, self.updated - self.created)

    def waited(self, now: float) -> float:
        """The longest any of its jobs waited for a runner (to now while one still waits); 0 when none did or its
        jobs weren't read."""
        return max((w for j in (self.jobs or ()) if (w := j.waited(now)) is not None), default=0.0)


@dataclass(frozen=True)
class Stuck:
    """A job that will not finish on its own, with what to do about it."""

    pipeline: Pipeline
    job: Job
    why: str
    fix: str
    rescue: bool = False  # re-running the pipeline would place it again (its target is no longer the route)


@dataclass
class Snapshot:
    """One project's CI at one moment: where new runs go and why, each target's health, runners, recent pipelines and
    what is stuck. `error` says why something could not be read; the rest is what could."""

    project: str
    provider: str
    order: tuple[str, ...]  # the preference in force (live override, else the project's file)
    order_source: str  # "live" (set from the Desk or `factory ci use`) or "file"
    current: str  # the target new runs go to now ("" before CI control first set it)
    routable: bool  # its workflows take their runner from the router, so the factory can move them
    steered: bool = False  # it declares [ci]: CI control keeps it on its order (others are only shown)
    problems: tuple[str, ...] = ()  # why its jobs would not follow the router
    targets: dict[str, Target] = field(default_factory=dict)
    health: dict[str, Health] = field(default_factory=dict)
    runners: tuple[Runner, ...] = ()
    pipelines: tuple[Pipeline, ...] = ()
    stuck: tuple[Stuck, ...] = ()
    gate: str = ""
    moves: tuple[dict, ...] = ()  # the controller's last decisions, newest first
    error: str = ""
    views: dict = field(default_factory=dict)  # pipeline id → its meaning (sfactory/ci/view.py View), for those read
    fields: dict = field(default_factory=dict)  # the project's [ci] as a settings form shows it (sfactory/ci/write.py)
    superseded: tuple[str, ...] = ()  # workflows a pull request starts whose older runs a new push leaves going
    default_branch: str = ""  # the project's default branch: its runs say how the project's code stands


@dataclass(frozen=True)
class Queue:
    """CI across snapshots now: jobs waiting for a runner and the longest wait, runs going, stuck jobs, and the own
    runners online and free."""

    waiting: int = 0
    longest: float | None = None
    running: int = 0
    stuck: int = 0
    free: int = 0  # own runners online and idle
    online: int = 0


def queue(snapshots: Iterable[Snapshot], now: float) -> Queue:
    """What waits for a runner across these snapshots: each queued job (a queued run whose jobs weren't read waits as
    one), how long the longest has, runs going, stuck jobs, and runners free of those online."""
    waits: list[float] = []
    running = stuck = free = online = 0
    for snap in snapshots:
        for pipe in snap.pipelines:
            if pipe.state is State.RUNNING:
                running += 1
            queued = [j for j in (pipe.jobs or ()) if j.state is State.QUEUED]
            if queued:
                waits += [w for j in queued if (w := j.waited(now)) is not None]
            elif pipe.state is State.QUEUED and pipe.created is not None:
                waits.append(max(0.0, now - pipe.created))
        stuck += len(snap.stuck)
        online += sum(h.online for h in snap.health.values())
        free += sum(max(0, h.online - h.busy) for h in snap.health.values())
    return Queue(len(waits), max(waits, default=None), running, stuck, free, online)
