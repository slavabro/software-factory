"""How long a flow's runs and steps take, how often a step fails, is retried or is sent back, and the words kept with
each failure and answer: worked out from the run log's `Run`s, nothing else. The model layer: no I/O, no flow's name,
no step's name. `measure` is the one place a figure is computed; `METRICS` is the one list of figures (the Desk's
columns, sorts, links to the runs behind a figure, the goals a task records and the API all read it).

A figure sums over projects (`__add__`): the samples are kept, never a median of medians."""

from __future__ import annotations

import dataclasses
import statistics
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from . import runlog

MIN_RUNS = 3  # fewer runs than this back a figure: it says how few, and the finding does not name a step
SHOWN_REASONS = 5  # the latest reasons a step shows (the panel and the API)
KINDS = ("agent", "script", "human", "flow")  # sdlc.KINDS, the step kinds of flow.plan (the contract test checks they agree)
SENT_BACK = "changes"  # a person's answer that sends the work back
ANSWERS = ("approved", "changes", "rejected")
WHY_RESULTS = ("failed", "changes", "rejected")  # a step attempt that ends so has a reason to read


class Span(NamedTuple):
    seconds: float
    run: str  # the run it happened in


@dataclass(frozen=True)
class Why:
    """One step attempt that ended badly or sent the work back, and the words kept with it ("" when none were)."""
    project: str  # the run's project: a figure summed over projects still links each reason to its own run
    run: str
    seq: int
    result: str
    cause: str
    text: str
    ended: str


def seconds(begun: str | None, ended: str | None) -> float | None:
    start, end = runlog.parse_ts(begun), runlog.parse_ts(ended)
    return max((end - start).total_seconds(), 0.0) if start and end else None


def median(spans: Iterable[Span]) -> float | None:
    values = [s.seconds for s in spans]
    return statistics.median(values) if values else None


def _merge(a: Mapping[str, int], b: Mapping[str, int]) -> dict[str, int]:
    return {k: a.get(k, 0) + b.get(k, 0) for k in (*a, *(k for k in b if k not in a))}


@dataclass(frozen=True)
class StepTimes:
    """One step over the window. `took`: each finished attempt of a script or agent step; `waits`: each answer a person
    gave a human step, from when it opened."""
    runs: int = 0  # runs in which the step began
    attempts: int = 0
    failed: int = 0  # attempts that ended `failed`
    retried: int = 0  # runs in which it ran more than once
    took: tuple[Span, ...] = ()
    waits: tuple[Span, ...] = ()
    answers: Mapping[str, int] = field(default_factory=dict)  # a person's answers by outcome
    whys: tuple[Why, ...] = ()

    @property
    def median_took(self) -> float | None:
        return median(self.took)

    @property
    def slowest(self) -> Span | None:
        return max(self.took, key=lambda s: (s.seconds, s.run), default=None)

    @property
    def median_wait(self) -> float | None:
        return median(self.waits)

    @property
    def failed_share(self) -> float | None:
        return self.failed / self.attempts if self.attempts else None

    @property
    def retried_share(self) -> float | None:
        return self.retried / self.runs if self.runs else None

    @property
    def answered(self) -> int:
        return sum(self.answers.values())

    @property
    def sent_back_share(self) -> float | None:
        return self.answers.get(SENT_BACK, 0) / self.answered if self.answered else None

    def __add__(self, other: StepTimes) -> StepTimes:
        return StepTimes(self.runs + other.runs, self.attempts + other.attempts, self.failed + other.failed,
                         self.retried + other.retried, self.took + other.took, self.waits + other.waits,
                         _merge(self.answers, other.answers),
                         tuple(sorted(self.whys + other.whys, key=lambda w: w.ended, reverse=True)))

    def as_dict(self) -> dict[str, Any]:
        """What a reader outside Python gets (api.encode): each step figure's value and backing, the answers, and the
        latest `SHOWN_REASONS` reasons; never the samples."""
        return {**summary(self, step=True), "answers": dict(self.answers),
                "whys": [dataclasses.asdict(w) for w in self.whys[:SHOWN_REASONS]]}


@dataclass(frozen=True)
class FlowTimes:
    """One flow over the window: its runs and each step's figures (by step id)."""
    started: int = 0  # runs, refused starts left out
    ended: int = 0
    finished: int = 0  # ended `ok`
    walls: tuple[Span, ...] = ()  # start to finish of each finished run
    steps: Mapping[str, StepTimes] = field(default_factory=dict)
    kinds: Mapping[str, str] = field(default_factory=dict)  # the plan's steps by id → kind, as `measure` read them

    @property
    def median_wall(self) -> float | None:
        return median(self.walls)

    @property
    def finish_share(self) -> float | None:
        return self.finished / self.ended if self.ended else None

    @property
    def answered(self) -> int:
        return sum(t.answered for t in self.steps.values())

    @property
    def sent_back_share(self) -> float | None:
        back = sum(t.answers.get(SENT_BACK, 0) for t in self.steps.values())
        return back / self.answered if self.answered else None

    def __add__(self, other: FlowTimes) -> FlowTimes:
        steps = {k: self.steps.get(k, StepTimes()) + other.steps.get(k, StepTimes())
                 for k in (*self.steps, *(k for k in other.steps if k not in self.steps))}
        return FlowTimes(self.started + other.started, self.ended + other.ended, self.finished + other.finished,
                         self.walls + other.walls, steps, {**self.kinds, **other.kinds})

    def as_dict(self) -> dict[str, Any]:
        """The flow's figures only (each step's travel with the step, `StepTimes.as_dict`): no samples, no reasons."""
        return summary(self, step=False)


def measure(runs: Iterable[runlog.Run], kinds: Mapping[str, str],
            reasons: Mapping[tuple[str, int], str]) -> FlowTimes:
    """The figures of `runs` of one flow. `kinds`: the flow's steps by id → agent, script or human (a step the flow
    no longer has is left out of the steps, its time stays in the run's); `reasons`: `runlog.reasons`."""
    started = ended = finished = 0
    walls: list[Span] = []
    acc: dict[str, dict[str, Any]] = {
        k: {"runs": 0, "attempts": 0, "failed": 0, "retried": 0, "took": [], "waits": [], "answers": {}, "whys": []}
        for k in kinds}
    for run in runs:
        if run.result == "skipped":
            continue
        started += 1
        if run.ended:
            ended += 1
            if run.result == "ok":
                finished += 1
                if (wall := seconds(run.started, run.ended)) is not None:
                    walls.append(Span(wall, run.id))
        seen: dict[str, int] = {}
        for s in run.steps:
            if s.step not in acc:
                continue
            a = acc[s.step]
            seen[s.step] = seen.get(s.step, 0) + 1
            a["attempts"] += 1
            if s.ended is None:
                continue
            took = seconds(s.begun, s.ended)
            if kinds[s.step] == "human":
                if s.person and not s.auto:
                    a["answers"][s.result] = a["answers"].get(s.result, 0) + 1
                    if took is not None:
                        a["waits"].append(Span(took, run.id))
            elif took is not None and s.result != "interrupted":
                a["took"].append(Span(took, run.id))
            if s.result == "failed":
                a["failed"] += 1
            if s.result in WHY_RESULTS and not (s.auto or kinds[s.step] == "human" and not s.person):
                a["whys"].append(Why(run.project, run.id, s.seq, s.result or "", s.cause, reasons.get((run.id, s.seq), ""),
                                     s.ended))
        for step, n in seen.items():
            acc[step]["runs"] += 1
            acc[step]["retried"] += n > 1
    steps = {k: StepTimes(a["runs"], a["attempts"], a["failed"], a["retried"], tuple(a["took"]), tuple(a["waits"]),
                          a["answers"], tuple(sorted(a["whys"], key=lambda w: w.ended, reverse=True)))
             for k, a in acc.items()}
    return FlowTimes(started, ended, finished, tuple(walls), steps, dict(kinds))


@dataclass(frozen=True)
class Finding:
    """Where the time in steps goes: the step with the most of it, its share, and the share that is people's waiting."""
    step: str
    share: float
    kind: str
    waiting: float
    runs: int


def finding(times: FlowTimes, kinds: Mapping[str, str]) -> Finding | None:
    """None below `MIN_RUNS` finished runs (the page says how few) or with no time recorded."""
    if times.finished < MIN_RUNS:
        return None
    spent = {k: sum(s.seconds for s in (*t.took, *t.waits)) for k, t in times.steps.items()}
    total = sum(spent.values())
    if total <= 0:
        return None
    top = max(spent, key=lambda k: (spent[k], k))
    waiting = sum(s.seconds for t in times.steps.values() for s in t.waits) / total
    return Finding(top, spent[top] / total, kinds.get(top, ""), waiting, times.started)  # every run whose step time counts


def _ran(run: runlog.Run, step: str) -> list[runlog.StepRow]:
    return [s for s in run.steps if s.step == step]


@dataclass(frozen=True)
class Metric:
    """One figure. `kinds`: the step kinds it applies to (empty: a figure of the whole flow). `value`: from the
    `FlowTimes` or `StepTimes`. `backing`: how many it rests on, counted in `noun`s (the "2 answers" beside a figure
    few back). `behind`: whether a run is one the figure counts in its numerator (the runs to dig into); its third
    argument is the figure's own times; `listed` says in words what those runs are. `moves`: the keys of the step
    settings that can move it (`ops.step_fields`)."""
    key: str
    label: str
    unit: str  # seconds | share
    kinds: tuple[str, ...]
    value: Callable[[Any], float | None]
    backing: Callable[[Any], int]
    noun: str  # run | attempt | answer
    behind: Callable[[runlog.Run, str, Any], bool]
    listed: str  # the runs behind it, in words: the head of /runs?figure=
    moves: tuple[str, ...] = ()

    @property
    def step(self) -> bool:
        return bool(self.kinds)


WORKS = ("agent", "script", "flow")  # the kinds whose time is work (a flow step: the flow it calls), not a person's wait
METRICS: tuple[Metric, ...] = (  # a step's figures in the order its panel shows them
    Metric("wall", "Median time", "seconds", (), lambda t: t.median_wall, lambda t: t.finished, "run",
           lambda r, _s, _t: r.result == "ok" and seconds(r.started, r.ended) is not None, "runs that finished"),
    Metric("finish", "Finished", "share", (), lambda t: t.finish_share, lambda t: t.ended, "run",
           lambda r, _s, _t: bool(r.ended) and r.result not in ("ok", "skipped"), "runs that did not finish"),
    Metric("sent-back", "Sent back", "share", (), lambda t: t.sent_back_share, lambda t: t.answered, "answer",
           lambda r, _s, t: any(t.kinds.get(s.step) == "human" and s.result == SENT_BACK and s.person and not s.auto
                                for s in r.steps),
           "runs where a person asked for changes"),
    Metric("took", "Median time", "seconds", WORKS, lambda t: t.median_took, lambda t: len(t.took), "attempt",
           lambda r, s, _t: any(x.result != "interrupted" and seconds(x.begun, x.ended) is not None for x in _ran(r, s)),
           "runs in which this step finished an attempt", ("model", "budget_minutes", "instructions", "makes")),
    Metric("slowest", "Slowest", "seconds", WORKS, lambda t: t.slowest.seconds if t.slowest else None,
           lambda t: len(t.took), "attempt", lambda r, _s, t: t.slowest is not None and r.id == t.slowest.run,
           "the run with the slowest attempt", ("model", "budget_minutes", "instructions")),
    Metric("failed", "Failed", "share", WORKS, lambda t: t.failed_share, lambda t: t.attempts, "attempt",
           lambda r, s, _t: any(x.result == "failed" for x in _ran(r, s)), "runs where this step failed",
           ("on_fail", "on_fail.retries", "instructions", "makes", "budget_minutes", "model")),
    Metric("retried", "Retried", "share", WORKS, lambda t: t.retried_share, lambda t: t.runs, "run",
           lambda r, s, _t: len(_ran(r, s)) > 1, "runs where this step ran more than once",
           ("on_fail", "on_fail.retries", "instructions", "makes")),
    Metric("wait", "Typical wait", "seconds", ("human",), lambda t: t.median_wait, lambda t: len(t.waits), "answer",
           lambda r, s, _t: any(x.person and not x.auto and seconds(x.begun, x.ended) is not None for x in _ran(r, s)),
           "runs where a person answered this step", ("asks",)),
    Metric("step-sent-back", "Sent back", "share", ("human",), lambda t: t.sent_back_share, lambda t: t.answered, "answer",
           lambda r, s, _t: any(x.result == SENT_BACK and x.person and not x.auto for x in _ran(r, s)),
           "runs where a person asked for changes at this step", ("asks", "instructions")),
)
BY_KEY = {m.key: m for m in METRICS}


def of_kind(kind: str) -> list[Metric]:
    """A step's figures, for a step of this kind, in panel order."""
    return [m for m in METRICS if kind in m.kinds]


def summary(times: Any, step: bool) -> dict[str, dict[str, float | int | None]]:
    """Each figure of this level: key → value and backing. The one way a figure leaves the model as data."""
    return {m.key: {"value": m.value(times), "backing": m.backing(times)} for m in METRICS if m.step == step}


def runs_behind(metric: Metric, runs: Iterable[runlog.Run], step: str, times: Any) -> list[runlog.Run]:
    """The runs a figure counts, newest first."""
    return sorted((r for r in runs if r.result != "skipped" and metric.behind(r, step, times)),
                  key=lambda r: r.started, reverse=True)
