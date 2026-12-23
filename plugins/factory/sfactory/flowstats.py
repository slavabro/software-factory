"""How long a flow's runs and steps take, how often a step fails, is retried or is sent back, and the words kept with
each failure and answer: worked out from the run log's `Run`s, nothing else. The model layer: no I/O, no flow's name,
no step's name. `measure` is the one place a figure is computed; `METRICS` is the one list of figures (the Desk's
columns, sorts, links to the runs behind a figure, the goals a task records and the API all read it). `rule` is the
ruler's (flow.ruler): where each task's time goes, failed runs by class, rework and failed rollouts, with each step's
figures from `measure`.

A figure sums over projects (`__add__`): the samples are kept, never a median of medians."""

from __future__ import annotations

import dataclasses
import datetime as dt
import statistics
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from . import causes, runlog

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
            reasons: Mapping[tuple[str, int], str], waits: Mapping[tuple[str, int], float] | None = None) -> FlowTimes:
    """The figures of `runs` of one flow. `kinds`: the flow's steps by id → agent, script or human (a step the flow
    no longer has is left out of the steps, its time stays in the run's); `reasons`: `runlog.reasons`; `waits`:
    `runlog.waits`, a person's waits inside agent steps, which are not the step's time."""
    waits = waits or {}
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
                a["took"].append(Span(max(took - waits.get((run.id, s.seq), 0.0), 0.0), run.id))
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


# ---- the ruler: where a task's time goes, what fails and what lands (flow.ruler reads it) ---------------------------

UNCLASSIFIED = "unclassified"  # a failure whose row has no class (written before every failure had one: causes.class_of)
ROLLOUT_WATCH = "factory:watch-deploy"  # the block whose failure after a landing is a failed rollout


def deploys(entry: Mapping[str, Any]) -> bool:
    """A step of the plan (flow.plan) that lands the work when it passes: the merge."""
    return str(entry.get("touches", "")).startswith("deploy")


@dataclass(frozen=True)
class Elapsed:
    """One task's time in a flow over the window (a run that acts on no task is its own): from its first run's start
    to its last one's end (the window's end while one is open), split into the machine's time (agent, script and flow
    steps, and a human step that passed on its own), the time it waited for a person (a human step that asks, and an
    agent step's wait for the answer to its question, `runlog.waits`), and the rest, waiting in a queue (for a place, the spend switch, the engine between steps, the next run)."""
    unit: str  # "task 12", or the run's id
    runs: tuple[str, ...]
    started: str
    ended: str | None  # None while a run of it is open
    seconds: float
    machine: float
    person: float
    repeated: float  # machine time in attempts of a step the task had run before (in this run or an earlier one)
    landed: bool  # a step that deploys (the merge) passed

    @property
    def queue(self) -> float:
        return max(self.seconds - self.machine - self.person, 0.0)

    def as_dict(self) -> dict[str, Any]:
        return {**{f.name: getattr(self, f.name) for f in dataclasses.fields(self)}, "queue": self.queue}


@dataclass(frozen=True)
class Rule:
    """One flow of one project over a window, as the ruler measures it (`rule`)."""
    tasks: tuple[Elapsed, ...] = ()
    ended: int = 0  # runs that ended, refused starts left out
    failed: int = 0  # of those, ended `failed`
    classes: Mapping[str, int] = field(default_factory=dict)  # failed runs by class (failure_class)
    landings: int = 0  # changes landed: by the lane (its record), else by a deploying step (the merge) that passed
    rollouts_failed: int = 0  # of those, whose rollout failed (the lane's record, or a failed ROLLOUT_WATCH step after)
    reverted: int = 0  # of those, undone by a revert that landed later (the lane's record)
    troubled: int = 0  # of those, whose rollout failed or that a revert undid: each landing once
    steps: Mapping[str, StepTimes] = field(default_factory=dict)  # flowstats.measure's, as the flow figures show them
    kinds: Mapping[str, str] = field(default_factory=dict)

    @property
    def failed_share(self) -> float | None:
        return self.failed / self.ended if self.ended else None

    @property
    def repeated_share(self) -> float | None:
        machine = sum(t.machine for t in self.tasks)
        return sum(t.repeated for t in self.tasks) / machine if machine else None

    @property
    def rollout_failed_share(self) -> float | None:
        """Of the landings, the share that needed a revert or whose rollout failed."""
        return self.troubled / self.landings if self.landings else None

    def as_dict(self) -> dict[str, Any]:
        """Each figure, the tasks behind them, and each step's time and failures (by class)."""
        done = [t for t in self.tasks if t.ended]
        medians = {k: statistics.median([getattr(t, k) for t in done]) if done else None
                   for k in ("seconds", "machine", "person", "queue")}
        return {"tasks": [t.as_dict() for t in self.tasks], "tasks_ended": len(done), "median": medians,
                "runs_ended": self.ended, "runs_failed": self.failed, "failed_share": self.failed_share,
                "classes": dict(self.classes), "repeated_share": self.repeated_share, "landings": self.landings,
                "rollouts_failed": self.rollouts_failed, "reverted": self.reverted, "troubled": self.troubled,
                "rollout_failed_share": self.rollout_failed_share,
                "steps": {k: _step_rule(t, self.kinds.get(k, "")) for k, t in self.steps.items()}}


def _step_rule(t: StepTimes, kind: str) -> dict[str, Any]:
    classes: dict[str, int] = {}
    for w in t.whys:
        if w.result == "failed":
            known = causes.class_of(w.cause) or UNCLASSIFIED
            classes[known] = classes.get(known, 0) + 1
    return {"kind": kind, "attempts": t.attempts, "failed": t.failed, "failed_share": t.failed_share,
            "classes": classes, "seconds": sum(s.seconds for s in t.took), "median_seconds": t.median_took,
            "waited": sum(s.seconds for s in t.waits)}


def failure_class(run: runlog.Run) -> str:
    """The class of a failed run (causes.py: world, budget, contract, change): the one its last failed step recorded
    where it failed; `world` when no step failed (the engine failed the run outside any step: a step owns every failure
    of the change); UNCLASSIFIED for a row written before every failure had a class."""
    failed = next((s for s in reversed(run.steps) if s.result == "failed"), None)
    return (causes.class_of(failed.cause) or UNCLASSIFIED) if failed else causes.WORLD


def rule(runs: Iterable[runlog.Run], entries: Iterable[Mapping[str, Any]], until: dt.datetime,
         waits: Mapping[tuple[str, int], float] | None = None, lane: Iterable[Any] = ()) -> Rule:
    """The ruler's figures of `runs` of one flow. `entries`: the flow's plan (flow.plan: each step's id, kind, block
    and what it touches); `until`: the window's end, where an open step or task is counted to; `waits`: `runlog.waits`,
    the time agent steps waited for a person's answer, which is the person's; `lane`: the lane's record
    (merge/queue.py entries): a change a run of this flow queued that landed is that run's landing, with its rollout
    and whether a later revert undid it."""
    waits = waits or {}
    lane = list(lane)
    landed_by = {e.by: e for e in lane if e.state == "landed"}
    undone = {e.revert_of for e in lane if e.state == "landed" and e.revert_of}
    plan = {e["id"]: e for e in entries}
    kinds = {k: str(e["kind"]) for k, e in plan.items()}
    live = [r for r in runs if r.result != "skipped"]
    units: dict[str, list[runlog.Run]] = {}
    for r in sorted(live, key=lambda r: r.started):
        units.setdefault(f"task {r.subject}" if r.on("task") else r.id, []).append(r)
    end_ts = until.isoformat(timespec="microseconds")
    tasks: list[Elapsed] = []
    landings = rollouts_failed = reverted = troubled = 0
    for unit, rs in units.items():
        machine = person = repeated = 0.0
        landed = False
        seen: set[str] = set()
        for r in rs:
            deployed = False
            if (e := landed_by.get(r.id)) is not None:  # the lane landed it: its record says how it went
                failed_rollout, was_reverted = e.rollout_state == "failed", e.pr in undone
                landings, landed = landings + 1, True
                rollouts_failed += failed_rollout
                reverted += was_reverted
                troubled += failed_rollout or was_reverted
            for s in r.steps:
                took = seconds(s.begun, s.ended or r.ended or end_ts) or 0.0
                kind = kinds.get(s.step, "")
                if kind == "human" and not s.auto or not kind and s.person:
                    person += took
                else:
                    asked = min(waits.get((r.id, s.seq), 0.0), took)
                    person += asked
                    machine += took - asked
                    repeated += took - asked if s.step in seen else 0.0
                seen.add(s.step)
                if r.id in landed_by:
                    continue
                if s.result == "ok" and deploys(plan.get(s.step, {})):
                    landings, deployed, landed = landings + 1, True, True
                elif deployed and s.result == "failed" and plan.get(s.step, {}).get("block") == ROLLOUT_WATCH:
                    rollouts_failed, troubled, deployed = rollouts_failed + 1, troubled + 1, False
        ended = None if any(not r.ended for r in rs) else max(str(r.ended) for r in rs)
        tasks.append(Elapsed(unit, tuple(r.id for r in rs), rs[0].started, ended,
                             seconds(rs[0].started, ended or end_ts) or 0.0, machine, person, repeated, landed))
    done = [r for r in live if r.ended]
    failed = [r for r in done if r.result == "failed"]
    classes: dict[str, int] = {}
    for r in failed:
        classes[failure_class(r)] = classes.get(failure_class(r), 0) + 1
    return Rule(tuple(tasks), len(done), len(failed), classes, landings, rollouts_failed, reverted, troubled,
                measure(live, kinds, {}, waits).steps, kinds)
