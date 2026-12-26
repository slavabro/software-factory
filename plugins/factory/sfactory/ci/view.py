"""What a pipeline means, for any CI system: its stages by name, each check once with its variants (a matrix), what
the check proves, the plumbing folded away, and how long each took against its usual. The Desk and `factory ci`
render this; neither reads jobs directly.

- **Plumbing** is a job or workflow that only runs CI itself: the provider's own (its router) and the project's
  (`[ci] plumbing`, e.g. a retry workflow). It is never a stage.
- **Stages** come from `[[ci.stages]]` (each claims jobs by name, in order) and, for jobs none claims, from when the
  jobs became ready (sfactory/ci/graph.py), named after what they hold.
- **A check** is one job, or one job run across a matrix: `Engine (linux)` and `Engine (macos)` are the check `Engine`
  with two variants.
- **Usual** is the spread of the same check's time (and the whole run's), and of its wait for a runner, in earlier
  passing runs of the same workflow on the default branch (sfactory/ui/fmt.py `spread`): slow, or a long wait, is
  outside it. Without four of them there is none, and nothing is marked.
"""

from __future__ import annotations

import fnmatch
import re
import time
from dataclasses import dataclass, field

from ..ui import fmt
from . import graph
from .model import Job, Pipeline, State
from .settings import CiSettings

MATRIX = re.compile(r"^(?P<name>.+?) \((?P<variant>[^()]+)\)$")


def matches(name: str, globs: tuple[str, ...] | list[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, g) for g in globs)


@dataclass(frozen=True)
class Variant:
    label: str  # "" for a check with one job
    job: Job


@dataclass
class Check:
    name: str
    proves: str
    variants: list[Variant] = field(default_factory=list)
    usual: fmt.Spread | None = None  # its time in earlier passing runs
    usual_wait: fmt.Spread | None = None  # its wait for a runner in them

    def waited_long(self, now: float) -> bool:
        """It waited for a runner longer than it usually strays (nothing to say without a usual)."""
        return self.usual_wait is not None and self.usual_wait.outside(self.waited(now))

    @property
    def state(self) -> State:
        return graph.rollup([v.job.state for v in self.variants])

    def took(self, now: float) -> float | None:
        """The check's time: its slowest variant (they run side by side)."""
        times = [t for v in self.variants if (t := v.job.took(now)) is not None]
        return max(times) if times else None

    def waited(self, now: float) -> float | None:
        waits = [w for v in self.variants if (w := v.job.waited(now)) is not None]
        return max(waits) if waits else None


@dataclass
class Stage:
    name: str
    checks: list[Check]
    gate: bool = False

    @property
    def state(self) -> State:
        return graph.rollup([c.state for c in self.checks])


@dataclass(frozen=True)
class SuiteRun:
    """One `[ci.suites]` suite as this run showed it: its shards, how long the slowest took against the budget, and whether
    the run proved the shards together ran every unit once (docs/designs/test-sharding.md)."""

    name: str
    shards: int  # shard jobs this run had
    slowest: float | None  # seconds the slowest took
    budget: int
    ceiling: int
    proof: State | None  # the verify job's state; None when this run had none

    @property
    def over(self) -> bool:
        """The slowest shard took clearly longer than the budget (a quarter over: a little is the machines' own noise)."""
        return self.slowest is not None and self.slowest > self.budget * 1.25

    @property
    def says(self) -> str:
        pace = f", slowest {fmt.duration(self.slowest)} of a {fmt.duration(float(self.budget))} budget" if self.slowest else ""
        proved = {State.PASSED: ", every unit ran once", State.FAILED: ", the shards together are NOT the suite"}.get(self.proof, "")  # type: ignore[arg-type]
        return f"{fmt.plural(self.shards, 'shard')}{pace}{proved}"

    @property
    def finding(self) -> str:
        """What a person can do, when only a person can: over the budget with every shard the ceiling allows in use."""
        if self.over and self.shards >= self.ceiling:
            return (f"{self.name}: its slowest shard took {fmt.duration(self.slowest)} against a {fmt.duration(float(self.budget))} "
                    f"budget with all {self.ceiling} shards in use: raise max_shards in [ci.suites.{self.name}], or speed "
                    "up its slowest tests (the split already balances by time)")
        return ""


@dataclass
class View:
    pipeline: Pipeline
    stages: list[Stage]
    plumbing: list[Job]
    skipped: list[Check]  # checks that did not run this time (a condition, a path filter): named, not drawn
    usual: fmt.Spread | None  # the whole run's time in earlier passing runs
    usual_wait: fmt.Spread | None = None  # its longest wait for a runner in them
    suites: list[SuiteRun] = field(default_factory=list)  # the declared test suites this run had, sharded

    def checks(self) -> list[Check]:
        return [c for s in self.stages for c in s.checks]

    def variants(self) -> int:
        return sum(len(c.variants) for c in self.checks())

    def slowest(self, now: float) -> Check | None:
        ran = [c for c in self.checks() if c.took(now) is not None and not self._is_gate(c)]
        return max(ran, key=lambda c: c.took(now) or 0.0, default=None)

    def _is_gate(self, check: Check) -> bool:
        return any(s.gate and check in s.checks for s in self.stages)


def proves(name: str, settings: CiSettings) -> str:
    return next((words for glob, words in settings.checks if fnmatch.fnmatchcase(name, glob)), "")


def build(p: Pipeline, settings: CiSettings, provider_plumbing: tuple[str, ...],
          history: list[Pipeline] | None = None) -> View:
    """The pipeline's meaning. `history`: earlier runs of the same workflow (with their jobs) to read the usual from."""
    jobs = list(p.jobs or ())
    globs = (*provider_plumbing, *settings.plumbing)
    whole = matches(p.workflow, settings.plumbing)  # a workflow that only runs CI itself: every job of it
    plumbing = [j for j in jobs if whole or matches(j.name, globs)]
    real = [j for j in jobs if j not in plumbing]
    ran = [j for j in real if j.state is not State.SKIPPED]
    skipped = _checks([j for j in real if j.state is State.SKIPPED], settings)
    claimed: dict[str, list[Job]] = {name: [] for name, _ in settings.stages}
    rest: list[Job] = []
    for j in ran:
        stage = next((name for name, js in settings.stages if matches(j.name, js)), None)
        (claimed[stage] if stage else rest).append(j)
    stages = [Stage(name, _checks(js, settings)) for name, js in claimed.items() if js]
    for st in graph.stages(tuple(rest), settings.gate):
        checks = _checks(list(st.jobs), settings)
        stages.append(Stage("Gate" if st.gate else _name(checks), checks, gate=st.gate))
    stages = _in_run_order(stages)
    view = View(p, stages, plumbing, skipped, None)
    view.suites = suite_runs(view, settings)
    if history:
        _usuals(view, history, settings, globs)
    return view


def suite_runs(view: View, settings: CiSettings, now: float | None = None) -> list[SuiteRun]:
    """Each declared suite this run had: its shard check (the variants of `<check> / shard`: one per shard) and its verify."""
    now = time.time() if now is None else now
    out = []
    for suite in settings.suites.values():
        # `<check> / shard` with a variant for each shard; one shard alone is a lone job `<check> / shard (1)`, not a matrix
        shards = [c for c in view.checks() if c.name.startswith(f"{suite.check} / shard")]
        if not shards:
            continue
        verify = next((c for c in view.checks() if c.name == f"{suite.check} / verify"), None)
        times = [t for c in shards if (t := c.took(now)) is not None]
        out.append(SuiteRun(suite.name, sum(len(c.variants) for c in shards), max(times) if times else None,
                            suite.budget_seconds, suite.max_shards, verify.state if verify else None))
    return out


def _checks(jobs: list[Job], settings: CiSettings) -> list[Check]:
    """One check per job, or per job run across a matrix: `X (a)` and `X (b)` together are `X` with two variants; a
    lone `X (manual)` is a job named so, not a matrix of one."""
    bases: dict[str, int] = {}
    for j in jobs:
        if m := MATRIX.match(j.name):
            bases[m.group("name")] = bases.get(m.group("name"), 0) + 1
    out: dict[str, Check] = {}
    for j in jobs:
        m = MATRIX.match(j.name)
        name, label = (m.group("name"), m.group("variant")) if m and bases[m.group("name")] > 1 else (j.name, "")
        check = out.setdefault(name, Check(name, proves(name, settings) or proves(j.name, settings)))
        check.variants.append(Variant(label, j))
    for c in out.values():
        c.variants.sort(key=lambda v: v.label)
    return list(out.values())


def _name(checks: list[Check]) -> str:
    """A stage's name when the project gives none: what it holds."""
    names = [c.name for c in checks]
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return f"{names[0]}, {names[1]} and {fmt.plural(len(names) - 2, 'more', 'more')}"


def _in_run_order(stages: list[Stage]) -> list[Stage]:
    def start(st: Stage) -> float:
        times = [v.job.created for c in st.checks for v in c.variants if v.job.created is not None]
        return min(times) if times else float("inf")

    gates = [s for s in stages if s.gate]
    return sorted((s for s in stages if not s.gate), key=start) + gates


def _usuals(view: View, history: list[Pipeline], settings: CiSettings, plumbing: tuple[str, ...]) -> None:
    earlier = [h for h in history if h.id != view.pipeline.id and h.state is State.PASSED
               and h.workflow == view.pipeline.workflow and (h.created or 0) < (view.pipeline.created or 0)]
    view.usual = fmt.spread([h.took() for h in earlier])
    times: dict[str, list[float]] = {}
    waits: dict[str, list[float]] = {}
    longest: list[float] = []
    for h in earlier:
        checks = _checks([j for j in h.jobs or () if not matches(j.name, plumbing) and j.state is State.PASSED],
                         settings)
        for c in checks:  # finished jobs: `now` is never read
            if (t := c.took(0)) is not None:
                times.setdefault(c.name, []).append(t)
            if (w := c.waited(0)) is not None:
                waits.setdefault(c.name, []).append(w)
        if (most := max((w for c in checks if (w := c.waited(0)) is not None), default=None)) is not None:
            longest.append(most)
    view.usual_wait = fmt.spread(longest)
    for c in view.checks():
        c.usual, c.usual_wait = fmt.spread(times.get(c.name, [])), fmt.spread(waits.get(c.name, []))


def verdict(view: View, gate: str, now: float) -> str:
    """The run in one sentence a person decides on (plain text)."""
    p, checks = view.pipeline, view.checks()
    real = [c for c in checks if not any(s.gate and c in s.checks for s in view.stages)]
    n = fmt.plural(view.variants() - sum(len(s.checks) for s in view.stages if s.gate), "check")
    took = fmt.duration(p.took())
    usual, slow = fmt.against(p.took(), view.usual)
    pace = (f", slower than usual ({usual})" if slow else f" ({usual})") if usual else ""
    failed = [c for c in real if c.state is State.FAILED]
    if p.state is State.FAILED or failed:
        names = ", ".join(_with_variants(c) for c in failed) or "the run"
        return f"Failed: {names}; {fmt.plural(len(real) - len(failed), 'other check')} passed."
    if not p.state.finished:
        done = sum(1 for c in real if c.state.finished)
        return f"Running: {done} of {fmt.plural(len(real), 'check')} done so far, {took} in."
    if p.state is State.CANCELLED:
        return "Cancelled before it finished (a newer push, or a person)."
    gated = f"{gate} passed: " if gate and any(s.gate for s in view.stages) else ""
    return f"{gated}all {n} passed in {took}{pace}."


def _with_variants(c: Check) -> str:
    bad = [v.label for v in c.variants if v.job.state is State.FAILED and v.label]
    return f"{c.name} ({', '.join(bad)})" if bad else c.name
